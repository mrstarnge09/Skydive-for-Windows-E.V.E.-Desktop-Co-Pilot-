# -*- coding: utf-8 -*-
r"""
Skydive for Windows — Real-Time Multimodal Live Client & Tool Dispatcher
Streams live desktop video + duplex audio to Gemini Live (gemini-4-live) and executes
Win32 desktop actions + transparent screen annotations in real time.
PACKAGE: skydive.live_client
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional

import websockets
from PySide6.QtCore import QObject, Signal

from .memory import EveMemoryManager
from .overlay import OverlayAnnotation, SkydiveOverlayWindow
from .plugins import PluginRegistry
from .win32 import (
    SkydiveInputController,
    capture_monitor_jpeg,
    capture_thumb_gray,
    compute_screen_diff,
)

GEMINI_LIVE_WS = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)

ACT_TOOLS = {
    "click",
    "click_element",
    "move_cursor",
    "drag",
    "scroll",
    "type_text",
    "press_key",
    "hotkey",
    "open_app",
    "open_url",
    "focus_window",
    "wait_seconds",
}

MUTATING_ACT_TOOLS = {
    "click",
    "click_element",
    "drag",
    "scroll",
    "type_text",
    "press_key",
    "hotkey",
    "open_app",
    "focus_window",
}

GUIDE_TOOLS = {
    "highlight_box",
    "circle_target",
    "arrow_to",
    "show_guide_banner",
    "clear_annotations",
    "list_windows",
    "inspect_ui_elements",
    "list_plugins",
    "start_app_guide",
    "check_mail",
    "task_complete",
}


def build_tool_declarations() -> List[Dict[str, Any]]:
    """Return Gemini Live NON_BLOCKING functionDeclarations for desktop control + visual annotations."""
    decls = [
        {
            "name": "click",
            "description": "Move cursor smoothly and click on the desktop using 0..1000 normalized screen coordinates.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "x": {"type": "INTEGER", "description": "Horizontal coordinate 0..1000 (0=left, 1000=right)."},
                    "y": {"type": "INTEGER", "description": "Vertical coordinate 0..1000 (0=top, 1000=bottom)."},
                    "button": {"type": "STRING", "description": "Mouse button: 'left' or 'right'. Default 'left'."},
                    "clicks": {"type": "INTEGER", "description": "1 for single click, 2 for double click. Default 1."},
                    "reason": {"type": "STRING", "description": "Brief label of target UI element."},
                },
                "required": ["x", "y"],
            },
        },
        {
            "name": "move_cursor",
            "description": "Move cursor to 0..1000 normalized screen coordinates without clicking (hover).",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "x": {"type": "INTEGER"},
                    "y": {"type": "INTEGER"},
                },
                "required": ["x", "y"],
            },
        },
        {
            "name": "drag",
            "description": "Press and drag mouse from (x1, y1) to (x2, y2) in 0..1000 normalized coordinates.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "x1": {"type": "INTEGER"},
                    "y1": {"type": "INTEGER"},
                    "x2": {"type": "INTEGER"},
                    "y2": {"type": "INTEGER"},
                },
                "required": ["x1", "y1", "x2", "y2"],
            },
        },
        {
            "name": "scroll",
            "description": "Scroll mouse wheel at (x, y). direction is 'up', 'down', 'left', or 'right'.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "x": {"type": "INTEGER"},
                    "y": {"type": "INTEGER"},
                    "direction": {"type": "STRING", "description": "'up', 'down', 'left', or 'right'."},
                    "amount": {"type": "INTEGER", "description": "Scroll notches (1..10). Default 3."},
                },
                "required": ["x", "y", "direction"],
            },
        },
        {
            "name": "type_text",
            "description": "Type Unicode text into the currently focused input field.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "text": {"type": "STRING", "description": "Exact text to type."},
                    "press_enter": {"type": "BOOLEAN", "description": "Whether to press Enter afterwards."},
                },
                "required": ["text"],
            },
        },
        {
            "name": "press_key",
            "description": "Press a single keyboard key (e.g. 'enter', 'tab', 'esc', 'backspace', 'win', 'f5').",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "key": {"type": "STRING"},
                },
                "required": ["key"],
            },
        },
        {
            "name": "hotkey",
            "description": "Press a keyboard shortcut combination, e.g. ['ctrl', 'c'] or ['alt', 'tab'].",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "keys": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
                "required": ["keys"],
            },
        },
        {
            "name": "open_app",
            "description": "Focus an open Windows app or launch it (e.g. 'notepad', 'chrome', 'calculator', 'terminal', 'settings').",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "app_name": {"type": "STRING"},
                },
                "required": ["app_name"],
            },
        },
        {
            "name": "open_url",
            "description": "Open an http/https URL (e.g. 'https://mail.google.com/mail/u/0/#search/job') directly in the default browser.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "url": {"type": "STRING", "description": "Valid http:// or https:// URL to open."},
                },
                "required": ["url"],
            },
        },
        {
            "name": "focus_window",
            "description": "Bring a visible window whose title contains title_query to the foreground.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "title_query": {"type": "STRING"},
                },
                "required": ["title_query"],
            },
        },
        {
            "name": "list_windows",
            "description": "Return titles of currently visible desktop windows.",
            "parameters": {"type": "OBJECT", "properties": {}},
        },
        {
            "name": "inspect_ui_elements",
            "description": (
                "Inspect interactive UI controls in the active Windows foreground window via UI Automation. "
                "Returns element IDs, roles, names, and exact 0..1000 normalized center/box coordinates."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "filter_text": {
                        "type": "STRING",
                        "description": "Optional case-insensitive filter matching element name or control role.",
                    },
                },
            },
        },
        {
            "name": "click_element",
            "description": "Click an element ID returned by the most recent inspect_ui_elements call.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "element_id": {"type": "INTEGER", "description": "Element ID from inspect_ui_elements."},
                    "button": {"type": "STRING", "description": "'left' or 'right'. Default 'left'."},
                    "clicks": {"type": "INTEGER", "description": "1 for single click, 2 for double click."},
                },
                "required": ["element_id"],
            },
        },
        {
            "name": "wait_seconds",
            "description": "Pause briefly for UI/page load (0.2 to 5.0 seconds).",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "seconds": {"type": "NUMBER"},
                },
                "required": ["seconds"],
            },
        },
        {
            "name": "highlight_box",
            "description": "Draw a glowing visual highlight box on the user's screen over a UI region (0..1000 coords) without clicking.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "x": {"type": "INTEGER", "description": "Left edge 0..1000."},
                    "y": {"type": "INTEGER", "description": "Top edge 0..1000."},
                    "width": {"type": "INTEGER", "description": "Box width 0..1000."},
                    "height": {"type": "INTEGER", "description": "Box height 0..1000."},
                    "label": {"type": "STRING", "description": "Short guidance caption."},
                    "step": {"type": "INTEGER", "description": "Optional step number badge (1, 2, 3...)."},
                    "color": {"type": "STRING", "description": "'cyan', 'amber', 'emerald', 'rose', 'violet', 'blue'."},
                },
                "required": ["x", "y", "width", "height"],
            },
        },
        {
            "name": "circle_target",
            "description": "Draw a pulsing circle around a button or icon at (x, y) in 0..1000 coordinates.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "x": {"type": "INTEGER"},
                    "y": {"type": "INTEGER"},
                    "radius": {"type": "INTEGER", "description": "Normalized radius (15..120). Default 35."},
                    "label": {"type": "STRING"},
                    "color": {"type": "STRING"},
                },
                "required": ["x", "y"],
            },
        },
        {
            "name": "arrow_to",
            "description": "Draw a glowing pointer arrow on screen pointing at (x, y) in 0..1000 coordinates.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "x": {"type": "INTEGER"},
                    "y": {"type": "INTEGER"},
                    "from_x": {"type": "INTEGER"},
                    "from_y": {"type": "INTEGER"},
                    "label": {"type": "STRING"},
                    "color": {"type": "STRING"},
                },
                "required": ["x", "y"],
            },
        },
        {
            "name": "show_guide_banner",
            "description": "Display a short instruction banner at the bottom center of the screen.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "text": {"type": "STRING"},
                },
                "required": ["text"],
            },
        },
        {
            "name": "clear_annotations",
            "description": "Remove all visual highlights, circles, arrows, and guide banners from the screen.",
            "parameters": {"type": "OBJECT", "properties": {}},
        },
        {
            "name": "list_plugins",
            "description": "List installed multi-app Skydive plugins, supported apps, actions, and interactive Guide playbooks.",
            "parameters": {"type": "OBJECT", "properties": {}},
        },
        {
            "name": "run_plugin_action",
            "description": (
                "Run a registered plugin action (e.g., plugin_id='windows_system', action='open_settings', "
                "params_json='{\"page\":\"display\"}'; or plugin_id='browser', action='open_url'; or plugin_id='devtools', action='git_status')."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "plugin_id": {"type": "STRING"},
                    "action": {"type": "STRING"},
                    "params_json": {"type": "STRING", "description": "JSON object string of arguments."},
                },
                "required": ["plugin_id", "action"],
            },
        },
        {
            "name": "start_app_guide",
            "description": (
                "Load an interactive visual Guide playbook for an app or topic (e.g. 'vscode', 'chrome', 'settings', "
                "'explorer', 'excel', 'word', 'terminal', 'spotify', 'comms', 'mail_setup') and highlight Step 1 on screen."
            ),
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "app_or_topic": {"type": "STRING"},
                },
                "required": ["app_or_topic"],
            },
        },
        {
            "name": "check_mail",
            "description": "Check recent unread emails or search mailbox via the configured IMAP mail notifier (optional keyword query).",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "limit": {"type": "INTEGER", "description": "Max emails to return (1..10). Default 5."},
                    "query": {"type": "STRING", "description": "Optional keyword search query (e.g. 'job', 'TCS')."},
                },
            },
        },
        {
            "name": "task_complete",
            "description": "Call when the requested desktop task or visual walkthrough is complete.",
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "summary": {"type": "STRING"},
                },
            },
        },
    ]
    for d in decls:
        d["behavior"] = "NON_BLOCKING"
    return decls


def build_setup_payload(
    model: str,
    voice_name: str,
    mode: str,
    resume_handle: Optional[str] = None,
) -> Dict[str, Any]:
    """Build Gemini Live setup message with sliding compression, session resumption, and fast VAD."""
    model_id = model if model.startswith("models/") else f"models/{model}"
    return {
        "setup": {
            "model": model_id,
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}}
                },
            },
            "inputAudioTranscription": {},
            "outputAudioTranscription": {},
            "realtimeInputConfig": {
                "automaticActivityDetection": {"silenceDurationMs": 260}
            },
            "contextWindowCompression": {"slidingWindow": {}},
            "sessionResumption": {"handle": resume_handle} if resume_handle else {},
            "systemInstruction": {"parts": [{"text": build_system_instruction(mode)}]},
            "tools": [{"functionDeclarations": build_tool_declarations()}],
        }
    }


def build_system_instruction(mode: str) -> str:
    mode_rules = {
        "Auto": (
            "MODE: AUTO. Decide smoothly between acting and guiding: "
            "If the user asks you to perform a task ('open...', 'click...', 'send...', 'type...', 'switch to...'), "
            "act directly using desktop tools. If the user asks how or where to do something ('how do I...', 'show me...', 'where is...'), "
            "use visual overlay tools (highlight_box, circle_target, arrow_to, show_guide_banner) to guide them without hijacking their mouse."
        ),
        "Act": (
            "MODE: ACT. Execute the user's request directly on the Windows desktop using click, type_text, hotkey, scroll, and open_app. "
            "After each action, inspect the updated screen stream before choosing the next action."
        ),
        "Guide": (
            "MODE: GUIDE ONLY. NEVER click, type, or press keys on the user's computer. "
            "Only use visual overlay tools (highlight_box, circle_target, arrow_to, show_guide_banner, clear_annotations) "
            "and brief spoken/text instructions to show the user exactly what to click or type."
        ),
    }.get(mode, "")

    return (
        "You are Skydive for Windows (powered by E.V.E.), a real-time desktop co-pilot watching the user's live Windows screen "
        "and listening to their voice or typed instructions.\n"
        "RULES:\n"
        "1. Be fast, direct, and concise. Speak naturally in short sentences—avoid long monologues.\n"
        "2. All coordinates are normalized 0..1000 on the primary monitor: (0,0) is top-left, (1000,1000) is bottom-right.\n"
        "3. Look carefully at the latest screen frame before clicking or annotating. Call inspect_ui_elements when you want exact Windows control bounds/IDs (and click_element to click by ID).\n"
        "4. Use list_plugins, start_app_guide, open_url, check_mail (with optional query), and run_plugin_action for multi-app workflows (Chrome/Gmail, VS Code, Excel, Settings, Spotify, Teams, etc.) instead of calling open_app('chrome') repeatedly.\n"
        "5. Inspect every tool result strictly: if ok is false or screen_changed is false, do NOT pretend it succeeded. Report the exact error once (e.g. Gmail IMAP needs a 16-char App Password) or use an explicit fallback such as open_url('https://mail.google.com/mail/u/0/#search/job').\n"
        "6. Never perform destructive operations (deleting files, formatting disks, closing unsaved work with Alt+F4).\n"
        "7. Never claim you clicked, opened a tab/URL/app, or viewed/navigated an email unless the tool returned ok=true and you visibly see it on the latest screen frame.\n"
        "8. Call task_complete once the goal is achieved.\n"
        f"{mode_rules}"
    )


class SkydiveToolDispatcher:
    """Executes tool calls safely according to current mode ('Auto', 'Act', 'Guide')."""

    SCREEN_CHANGE_THRESHOLD = 0.004

    def __init__(
        self,
        controller: SkydiveInputController,
        overlay: Optional[SkydiveOverlayWindow] = None,
        on_action_event: Optional[Callable[[str], None]] = None,
        on_state_hint: Optional[Callable[[str], None]] = None,
        verify_screen_diff: bool = True,
        plugins: Optional[PluginRegistry] = None,
    ):
        self.controller = controller
        self.overlay = overlay
        self.on_action_event = on_action_event
        self.on_state_hint = on_state_hint
        self.verify_screen_diff = verify_screen_diff
        self.plugins = plugins or PluginRegistry(controller=controller)
        self.mode: str = "Auto"
        self.paused: bool = False

    def _grab_thumb(self):
        if not self.verify_screen_diff or not isinstance(self.controller, SkydiveInputController):
            return None
        return capture_thumb_gray(self.controller.monitor_index)

    def _attach_screen_diff(self, res: Dict[str, Any], before_thumb) -> Dict[str, Any]:
        if before_thumb is None or not res.get("ok"):
            return res
        time.sleep(0.12)
        after_thumb = self._grab_thumb()
        if after_thumb is None:
            return res
        diff = compute_screen_diff(before_thumb, after_thumb)
        changed = diff >= self.SCREEN_CHANGE_THRESHOLD
        res["screen_changed"] = changed
        res["diff_score"] = round(diff, 4)
        if not changed:
            res["note"] = "No visible change detected. Inspect the updated frame or call inspect_ui_elements before repeating."
        return res

    def set_mode(self, mode: str) -> None:
        if mode in ("Auto", "Act", "Guide"):
            self.mode = mode

    def _emit_log(self, msg: str) -> None:
        if self.on_action_event:
            self.on_action_event(msg)

    def _emit_ripple(self, nx: float, ny: float, label: str = "", color: str = "emerald") -> None:
        if self.overlay:
            self.overlay.push_annotation(
                OverlayAnnotation(kind="ripple", nx=nx, ny=ny, label=label, color_name=color, ttl=0.95)
            )

    def execute(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if self.paused or self.controller.abort_event.is_set():
            return {"ok": False, "error": "Execution paused or aborted by user."}

        if self.mode == "Guide" and name in ACT_TOOLS:
            return {
                "ok": False,
                "error": "Currently in Guide mode. Do not control mouse/keyboard; use highlight_box, circle_target, or arrow_to instead.",
            }

        try:
            before_thumb = self._grab_thumb() if name in MUTATING_ACT_TOOLS else None

            if name == "click":
                nx, ny = float(args["x"]), float(args["y"])
                btn = str(args.get("button", "left")).lower()
                clicks = max(1, min(3, int(args.get("clicks", 1))))
                reason = str(args.get("reason", "")).strip()
                if self.on_state_hint:
                    self.on_state_hint("acting")
                px, py = self.controller.click(nx, ny, button=btn, clicks=clicks)
                self._emit_ripple(nx, ny, label=reason or f"{btn} click", color="emerald")
                self._emit_log(f"click({int(nx)}, {int(ny)}, {btn}x{clicks}) {reason}".strip())
                return self._attach_screen_diff({"ok": True, "screen_px": [px, py]}, before_thumb)

            if name == "click_element":
                eid = int(args["element_id"])
                el = self.controller.get_cached_element(eid)
                if not el:
                    return {"ok": False, "error": f"Unknown element_id {eid}. Call inspect_ui_elements first."}
                nx, ny = float(el["cx"]), float(el["cy"])
                btn = str(args.get("button", "left")).lower()
                clicks = max(1, min(3, int(args.get("clicks", 1))))
                label = str(el.get("name") or el.get("role") or f"#{eid}")
                if self.on_state_hint:
                    self.on_state_hint("acting")
                px, py = self.controller.click(nx, ny, button=btn, clicks=clicks)
                self._emit_ripple(nx, ny, label=label, color="emerald")
                self._emit_log(f"click_element(#{eid} {label!r} @ {int(nx)},{int(ny)})")
                return self._attach_screen_diff(
                    {"ok": True, "element_id": eid, "name": label, "screen_px": [px, py]},
                    before_thumb,
                )

            if name == "move_cursor":
                nx, ny = float(args["x"]), float(args["y"])
                if self.on_state_hint:
                    self.on_state_hint("acting")
                px, py = self.controller.move_cursor(nx, ny)
                self._emit_ripple(nx, ny, label="hover", color="cyan")
                self._emit_log(f"move_cursor({int(nx)}, {int(ny)})")
                return {"ok": True, "screen_px": [px, py]}

            if name == "drag":
                x1, y1, x2, y2 = float(args["x1"]), float(args["y1"]), float(args["x2"]), float(args["y2"])
                if self.on_state_hint:
                    self.on_state_hint("acting")
                p1, p2 = self.controller.drag(x1, y1, x2, y2)
                self._emit_ripple(x2, y2, label="drop", color="emerald")
                self._emit_log(f"drag({int(x1)},{int(y1)} -> {int(x2)},{int(y2)})")
                return self._attach_screen_diff({"ok": True, "from_px": list(p1), "to_px": list(p2)}, before_thumb)

            if name == "scroll":
                nx, ny = float(args["x"]), float(args["y"])
                direction = str(args.get("direction", "down")).lower()
                amount = max(1, min(10, int(args.get("amount", 3))))
                step = 120 * amount
                dx, dy = 0, 0
                if direction == "up":
                    dy = step
                elif direction == "down":
                    dy = -step
                elif direction == "right":
                    dx = step
                elif direction == "left":
                    dx = -step
                if self.on_state_hint:
                    self.on_state_hint("acting")
                self.controller.scroll(nx, ny, dy=dy, dx=dx)
                self._emit_ripple(nx, ny, label=f"scroll {direction}", color="cyan")
                self._emit_log(f"scroll({direction} x{amount})")
                return self._attach_screen_diff({"ok": True, "direction": direction, "amount": amount}, before_thumb)

            if name == "type_text":
                text = str(args.get("text", ""))
                enter = bool(args.get("press_enter", False))
                if self.on_state_hint:
                    self.on_state_hint("acting")
                ok, msg = self.controller.type_text(text, press_enter=enter)
                preview = (text[:28] + "…") if len(text) > 28 else text
                self._emit_log(f"type_text({preview!r}, enter={enter}) -> {msg}")
                return self._attach_screen_diff({"ok": ok, "message": msg}, before_thumb)

            if name == "press_key":
                key = str(args.get("key", ""))
                if self.on_state_hint:
                    self.on_state_hint("acting")
                ok, msg = self.controller.press_key(key)
                self._emit_log(f"press_key({key!r})")
                return self._attach_screen_diff({"ok": ok, "message": msg}, before_thumb)

            if name == "hotkey":
                keys = [str(k) for k in args.get("keys", [])]
                if self.on_state_hint:
                    self.on_state_hint("acting")
                ok, msg = self.controller.hotkey(keys)
                self._emit_log(f"hotkey({'+'.join(keys)}) -> {msg}")
                return self._attach_screen_diff({"ok": ok, "message": msg}, before_thumb)

            if name == "open_app":
                app = str(args.get("app_name", ""))
                if self.on_state_hint:
                    self.on_state_hint("acting")
                ok, msg = self.controller.open_app(app)
                self._emit_log(f"open_app({app!r}) -> {msg}")
                return self._attach_screen_diff({"ok": ok, "message": msg}, before_thumb)

            if name == "open_url":
                url = str(args.get("url", "")).strip()
                if self.on_state_hint:
                    self.on_state_hint("acting")
                res = self.plugins.execute_action("browser", "open_url", {"url": url}, guide_only=False)
                self._emit_log(f"open_url({url!r}) -> ok={res.get('ok')}")
                return res

            if name == "focus_window":
                q = str(args.get("title_query", ""))
                if self.on_state_hint:
                    self.on_state_hint("acting")
                ok, msg = self.controller.focus_window(q)
                self._emit_log(f"focus_window({q!r}) -> {msg}")
                return self._attach_screen_diff({"ok": ok, "message": msg}, before_thumb)

            if name == "list_windows":
                wins = [w["title"] for w in self.controller.list_windows()[:25]]
                self._emit_log(f"list_windows() -> {len(wins)} open")
                return {"ok": True, "windows": wins}

            if name == "inspect_ui_elements":
                flt = str(args.get("filter_text", ""))
                res = self.controller.inspect_ui_elements(filter_text=flt)
                cnt = res.get("count", len(res.get("elements", [])))
                self._emit_log(f"inspect_ui_elements({flt!r}) -> {cnt} controls")
                return res

            if name == "wait_seconds":
                sec = max(0.1, min(5.0, float(args.get("seconds", 0.5))))
                time.sleep(sec)
                self._emit_log(f"wait({sec:.1f}s)")
                return {"ok": True, "waited": sec}

            if name == "highlight_box":
                if self.on_state_hint:
                    self.on_state_hint("guiding")
                if self.overlay:
                    self.overlay.push_annotation(
                        OverlayAnnotation(
                            kind="box",
                            nx=float(args["x"]),
                            ny=float(args["y"]),
                            nw=float(args["width"]),
                            nh=float(args["height"]),
                            label=str(args.get("label", "")),
                            step=int(args["step"]) if args.get("step") is not None else None,
                            color_name=str(args.get("color", "cyan")),
                            ttl=25.0,
                        )
                    )
                self._emit_log(f"highlight_box({args.get('label', '')})")
                return {"ok": True}

            if name == "circle_target":
                if self.on_state_hint:
                    self.on_state_hint("guiding")
                rad = float(args.get("radius", 35))
                if self.overlay:
                    self.overlay.push_annotation(
                        OverlayAnnotation(
                            kind="circle",
                            nx=float(args["x"]),
                            ny=float(args["y"]),
                            nw=rad * 2.0,
                            nh=rad * 2.0,
                            label=str(args.get("label", "")),
                            color_name=str(args.get("color", "amber")),
                            ttl=25.0,
                        )
                    )
                self._emit_log(f"circle_target({args.get('label', '')})")
                return {"ok": True}

            if name == "arrow_to":
                if self.on_state_hint:
                    self.on_state_hint("guiding")
                if self.overlay:
                    self.overlay.push_annotation(
                        OverlayAnnotation(
                            kind="arrow",
                            nx=float(args["x"]),
                            ny=float(args["y"]),
                            from_nx=float(args["from_x"]) if args.get("from_x") is not None else None,
                            from_ny=float(args["from_y"]) if args.get("from_y") is not None else None,
                            label=str(args.get("label", "")),
                            color_name=str(args.get("color", "cyan")),
                            ttl=25.0,
                        )
                    )
                self._emit_log(f"arrow_to({args.get('label', '')})")
                return {"ok": True}

            if name == "show_guide_banner":
                if self.on_state_hint:
                    self.on_state_hint("guiding")
                txt = str(args.get("text", ""))
                if self.overlay:
                    self.overlay.set_banner(txt)
                self._emit_log(f"banner: {txt}")
                return {"ok": True}

            if name == "clear_annotations":
                if self.overlay:
                    self.overlay.clear_all()
                self._emit_log("clear_annotations()")
                return {"ok": True}

            if name == "list_plugins":
                summary = self.plugins.list_summary()
                self._emit_log(f"list_plugins() -> {len(summary)} plugins")
                return {"ok": True, "plugins": summary}

            if name == "run_plugin_action":
                pid = str(args.get("plugin_id", "")).strip()
                act = str(args.get("action", "")).strip()
                raw_params = args.get("params_json", "{}")
                try:
                    p_dict = json.loads(raw_params) if isinstance(raw_params, str) else dict(raw_params or {})
                except Exception:
                    p_dict = {}
                res = self.plugins.execute_action(
                    pid, act, p_dict, guide_only=(self.mode == "Guide")
                )
                self._emit_log(f"plugin({pid}.{act}) -> ok={res.get('ok')}")
                return res

            if name == "start_app_guide":
                query = str(args.get("app_or_topic", "")).strip()
                playbook = self.plugins.find_guide(query)
                if not playbook:
                    avail = [g.guide_id for g in self.plugins.list_all_guides()]
                    return {"ok": False, "error": f"No guide found for {query!r}. Available: {avail}"}
                if self.on_state_hint:
                    self.on_state_hint("guiding")
                if self.overlay and playbook.steps:
                    s1 = playbook.steps[0]
                    self.overlay.clear_all()
                    self.overlay.set_banner(f"[{playbook.app_name}] Step 1/{len(playbook.steps)}: {s1.title} — {s1.instruction}")
                    if s1.hint_control and isinstance(self.controller, SkydiveInputController):
                        uia = self.controller.inspect_ui_elements(filter_text=s1.hint_control)
                        if uia.get("ok") and uia.get("elements"):
                            bx, by, bw, bh = uia["elements"][0]["box"]
                            self.overlay.push_annotation(
                                OverlayAnnotation(
                                    kind="box", nx=bx, ny=by, nw=bw, nh=bh,
                                    label=s1.title, step=1, color_name="amber", ttl=25.0
                                )
                            )
                self._emit_log(f"start_app_guide({playbook.guide_id}) -> {len(playbook.steps)} steps")
                return {
                    "ok": True,
                    "guide_id": playbook.guide_id,
                    "app_name": playbook.app_name,
                    "summary": playbook.summary,
                    "steps": [
                        {"step": i + 1, "title": st.title, "instruction": st.instruction, "shortcut": st.shortcut}
                        for i, st in enumerate(playbook.steps)
                    ],
                }

            if name == "check_mail":
                limit = int(args.get("limit", 5))
                query = str(args.get("query", "")).strip()
                if query:
                    res = self.plugins.execute_action(
                        "mail", "search_mail", {"query": query, "limit": limit}, guide_only=False
                    )
                    self._emit_log(f"check_mail(query={query!r}) -> ok={res.get('ok')}")
                else:
                    res = self.plugins.execute_action("mail", "check_mail", {"limit": limit}, guide_only=False)
                    self._emit_log(f"check_mail() -> ok={res.get('ok')}")
                return res

            if name == "task_complete":
                summary = str(args.get("summary", "Done"))
                if self.on_state_hint:
                    self.on_state_hint("listening")
                self._emit_log(f"complete: {summary}")
                return {"ok": True, "summary": summary}

            return {"ok": False, "error": f"Unknown tool: {name}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


class SkydiveLiveWorker(QObject):
    """
    Runs a live bidirectional WebSocket session in a background thread:
    - Streams live desktop screenshots (~1.5 FPS + immediate post-action refresh)
    - Streams live microphone PCM16 audio
    - Receives live voice PCM24 audio, transcriptions, and tool calls
    """

    connected_sig = Signal(bool, str)
    state_sig = Signal(str)  # idle | listening | thinking | acting | guiding | paused
    transcript_sig = Signal(str, str)  # role ('user' | 'assistant' | 'system'), text
    action_log_sig = Signal(str)
    audio_out_sig = Signal(bytes)
    barge_in_sig = Signal()
    acting_changed_sig = Signal(bool)

    def __init__(
        self,
        controller: SkydiveInputController,
        overlay: Optional[SkydiveOverlayWindow] = None,
        plugins: Optional[PluginRegistry] = None,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.controller = controller
        self.overlay = overlay
        self.plugins = plugins or PluginRegistry(controller=controller)
        self.dispatcher = SkydiveToolDispatcher(
            controller=controller,
            overlay=overlay,
            on_action_event=lambda m: self.action_log_sig.emit(m),
            on_state_hint=self._on_tool_state_hint,
            plugins=self.plugins,
        )

        self.model: str = "gemini-4-live"
        self.voice_name: str = "Kore"
        self.fps: float = 1.5
        self.vision_enabled: bool = True
        self.monitor_index: int = 1

        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._audio_q: Optional[asyncio.Queue] = None
        self._text_q: Optional[asyncio.Queue] = None
        self._frame_trigger: Optional[asyncio.Event] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._running: bool = False
        self._paused: bool = False
        self._resume_handle: Optional[str] = None

        self._memory = None
        if EveMemoryManager is not None:
            try:
                self._memory = EveMemoryManager()
            except Exception:
                self._memory = None

    def _on_tool_state_hint(self, state: str) -> None:
        self.state_sig.emit(state)
        self.acting_changed_sig.emit(state == "acting")

    def set_mode(self, mode: str) -> None:
        self.dispatcher.set_mode(mode)

    def set_vision_enabled(self, enabled: bool) -> None:
        self.vision_enabled = enabled

    def is_running(self) -> bool:
        return self._running

    def start_session(
        self,
        model: str = "gemini-4-live",
        voice_name: str = "Kore",
        fps: float = 1.5,
        mode: str = "Auto",
    ) -> None:
        if self._running:
            return
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            self.connected_sig.emit(False, "GEMINI_API_KEY is not set.")
            self.transcript_sig.emit("system", "Set GEMINI_API_KEY in Windows environment variables first.")
            return

        self.model = model
        self.voice_name = voice_name
        self.fps = max(0.5, min(3.0, float(fps)))
        self.dispatcher.set_mode(mode)
        self.dispatcher.paused = False
        self._paused = False
        self.controller.clear_abort()
        self._running = True

        self._thread = threading.Thread(target=self._run_thread, args=(api_key,), daemon=True)
        self._thread.start()

    def stop_session(self) -> None:
        self._running = False
        self._resume_handle = None
        self.controller.request_abort()
        self.acting_changed_sig.emit(False)
        self.barge_in_sig.emit()
        if self._loop and self._stop_event:
            self._loop.call_soon_threadsafe(self._stop_event.set)
        self.state_sig.emit("idle")

    def pause_or_interrupt(self, reason: str = "Stopped") -> None:
        """Abort current autonomous execution immediately without tearing down session if connected."""
        self.controller.request_abort()
        self.dispatcher.paused = True
        self._paused = True
        self.acting_changed_sig.emit(False)
        self.barge_in_sig.emit()
        self.state_sig.emit("paused")
        self.transcript_sig.emit("system", reason)
        if self._loop:
            self._loop.call_soon_threadsafe(self._clear_pending_queues)

    def _clear_pending_queues(self) -> None:
        for q in (self._audio_q, self._text_q):
            if q is None:
                continue
            while not q.empty():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    break

    def resume_after_pause(self) -> None:
        self.controller.clear_abort()
        self.dispatcher.paused = False
        self._paused = False
        if self._running:
            self.state_sig.emit("listening")
            if self._loop and self._frame_trigger:
                self._loop.call_soon_threadsafe(self._frame_trigger.set)

    def push_audio_chunk(self, pcm_bytes: bytes) -> None:
        if not self._running or self._paused or not self._loop or not self._audio_q:
            return
        self._loop.call_soon_threadsafe(self._enqueue_audio, pcm_bytes)

    def _enqueue_audio(self, pcm_bytes: bytes) -> None:
        if self._audio_q is None:
            return
        if self._audio_q.qsize() > 40:
            try:
                self._audio_q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        self._audio_q.put_nowait(pcm_bytes)

    def send_text(self, text: str) -> None:
        clean = text.strip()
        if not clean:
            return
        self.resume_after_pause()
        self.transcript_sig.emit("user", clean)
        if self._memory:
            try:
                self._memory.remember("user", clean)
            except Exception:
                pass
        if not self._running:
            self.start_session(model=self.model, voice_name=self.voice_name, fps=self.fps, mode=self.dispatcher.mode)
            # Wait briefly for loop init on worker thread
            for _ in range(30):
                if self._loop and self._text_q:
                    break
                time.sleep(0.05)
        if self._loop and self._text_q:
            self._loop.call_soon_threadsafe(self._text_q.put_nowait, clean)

    def _run_thread(self, api_key: str) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._audio_q = asyncio.Queue()
        self._text_q = asyncio.Queue()
        self._frame_trigger = asyncio.Event()
        self._stop_event = asyncio.Event()
        try:
            loop.run_until_complete(self._session_main(api_key))
        except Exception as exc:
            self.connected_sig.emit(False, f"Live session error: {exc}")
            self.transcript_sig.emit("system", f"Session error: {exc}")
        finally:
            self._running = False
            self.acting_changed_sig.emit(False)
            self.state_sig.emit("idle")
            loop.close()
            self._loop = None

    async def _session_main(self, api_key: str) -> None:
        url = f"{GEMINI_LIVE_WS}?key={api_key}"
        reconnect_attempts = 0

        while not self._stop_event.is_set():
            setup_payload = build_setup_payload(
                model=self.model,
                voice_name=self.voice_name,
                mode=self.dispatcher.mode,
                resume_handle=self._resume_handle,
            )
            reconnect_requested = False

            async with websockets.connect(url, max_size=8 * 1024 * 1024) as ws:
                await ws.send(json.dumps(setup_payload))
                first_raw = await asyncio.wait_for(ws.recv(), timeout=15)
                first_msg = json.loads(first_raw)
                if "setupComplete" not in first_msg:
                    raise RuntimeError(f"Unexpected setup response: {first_msg}")

                reconnect_attempts = 0
                self.connected_sig.emit(True, f"Connected ({self.model})")
                self.state_sig.emit("listening")

                tasks = [
                    asyncio.create_task(self._video_sender(ws)),
                    asyncio.create_task(self._audio_sender(ws)),
                    asyncio.create_task(self._text_sender(ws)),
                    asyncio.create_task(self._receiver(ws)),
                    asyncio.create_task(self._stop_event.wait()),
                ]
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for t in pending:
                    t.cancel()
                for t in done:
                    exc = t.exception()
                    if exc and not isinstance(exc, asyncio.CancelledError):
                        if self._resume_handle and not self._stop_event.is_set() and reconnect_attempts < 3:
                            reconnect_requested = True
                        else:
                            raise exc
                if not self._stop_event.is_set() and self._resume_handle and reconnect_attempts < 3:
                    reconnect_requested = True

            if not reconnect_requested or self._stop_event.is_set():
                break
            reconnect_attempts += 1
            self.transcript_sig.emit("system", f"Resuming live session (attempt {reconnect_attempts})...")
            await asyncio.sleep(0.35)

    async def _send_fresh_frame(self, ws, force: bool = False, last_hash: Optional[List[str]] = None) -> None:
        if not self.vision_enabled:
            return
        jpg, _rect = await asyncio.to_thread(capture_monitor_jpeg, self.monitor_index, 1280, 70)
        digest = hashlib.blake2b(jpg, digest_size=8).hexdigest()
        if not force and last_hash is not None and last_hash[0] == digest:
            return
        if last_hash is not None:
            last_hash[0] = digest
        b64 = base64.b64encode(jpg).decode("ascii")
        await ws.send(json.dumps({"realtimeInput": {"video": {"mimeType": "image/jpeg", "data": b64}}}))

    async def _video_sender(self, ws) -> None:
        last_hash = [""]
        last_keepalive = 0.0
        interval = 1.0 / max(0.5, self.fps)
        # Push initial screen immediately
        await self._send_fresh_frame(ws, force=True, last_hash=last_hash)
        last_keepalive = time.monotonic()

        while not self._stop_event.is_set():
            triggered = False
            try:
                await asyncio.wait_for(self._frame_trigger.wait(), timeout=interval)
                self._frame_trigger.clear()
                triggered = True
            except asyncio.TimeoutError:
                pass
            if self._stop_event.is_set():
                break
            if self._paused:
                continue
            now = time.monotonic()
            force = triggered or ((now - last_keepalive) >= 3.0)
            await self._send_fresh_frame(ws, force=force, last_hash=last_hash)
            if force:
                last_keepalive = now

    async def _audio_sender(self, ws) -> None:
        while not self._stop_event.is_set():
            chunk = await self._audio_q.get()
            if self._paused or self._stop_event.is_set():
                continue
            b64 = base64.b64encode(chunk).decode("ascii")
            await ws.send(
                json.dumps({"realtimeInput": {"audio": {"mimeType": "audio/pcm;rate=16000", "data": b64}}})
            )

    async def _text_sender(self, ws) -> None:
        while not self._stop_event.is_set():
            prompt = await self._text_q.get()
            if self._stop_event.is_set():
                break
            self.state_sig.emit("thinking")
            await self._send_fresh_frame(ws, force=True)
            await ws.send(
                json.dumps(
                    {
                        "clientContent": {
                            "turns": [{"role": "user", "parts": [{"text": prompt}]}],
                            "turnComplete": True,
                        }
                    }
                )
            )

    async def _receiver(self, ws) -> None:
        in_buf: List[str] = []
        out_buf: List[str] = []

        async for raw in ws:
            if self._stop_event.is_set():
                break
            msg = json.loads(raw)

            resumption = msg.get("sessionResumptionUpdate")
            if isinstance(resumption, dict) and resumption.get("resumable") and resumption.get("newHandle"):
                self._resume_handle = str(resumption["newHandle"])

            if "goAway" in msg and self._resume_handle:
                # Server signaled imminent disconnect; exit receiver to resume cleanly with handle
                break

            tool_call = msg.get("toolCall")
            if tool_call:
                function_responses = []
                for fn in tool_call.get("functionCalls", []):
                    name = fn.get("name", "")
                    args = fn.get("args", {}) or {}
                    call_id = fn.get("id", "")
                    if self._paused:
                        result = {
                            "ok": False,
                            "paused": True,
                            "error": "PAUSED BY USER. Stop immediately and do not speak or call any tools until the user resumes.",
                        }
                    else:
                        result = await asyncio.to_thread(self.dispatcher.execute, name, args)
                    if isinstance(result, dict):
                        result.setdefault("scheduling", "WHEN_IDLE")
                    function_responses.append({"id": call_id, "name": name, "response": result})
                if self._paused:
                    out_buf.clear()
                    in_buf.clear()
                else:
                    # Push updated desktop frame right after action execution
                    if self._frame_trigger:
                        self._frame_trigger.set()
                    await self._send_fresh_frame(ws, force=True)
                await ws.send(json.dumps({"toolResponse": {"functionResponses": function_responses}}))
                continue

            sc = msg.get("serverContent")
            if not sc:
                continue

            if self._paused:
                out_buf.clear()
                in_buf.clear()
                continue

            if sc.get("interrupted"):
                self.barge_in_sig.emit()
                self.acting_changed_sig.emit(False)
                out_buf.clear()
                self.state_sig.emit("listening")
                continue

            in_t = sc.get("inputTranscription")
            if in_t and in_t.get("text"):
                in_buf.append(in_t["text"])

            out_t = sc.get("outputTranscription")
            if out_t and out_t.get("text"):
                out_buf.append(out_t["text"])

            model_turn = sc.get("modelTurn")
            if model_turn:
                for part in model_turn.get("parts", []):
                    inline = part.get("inlineData")
                    if inline and str(inline.get("mimeType", "")).startswith("audio/"):
                        pcm = base64.b64decode(inline["data"])
                        self.audio_out_sig.emit(pcm)
                    if part.get("text"):
                        out_buf.append(part["text"])

            if sc.get("turnComplete"):
                if in_buf:
                    u_txt = "".join(in_buf).strip()
                    in_buf.clear()
                    if u_txt:
                        self.transcript_sig.emit("user", u_txt)
                if out_buf:
                    a_txt = "".join(out_buf).strip()
                    out_buf.clear()
                    if a_txt:
                        self.transcript_sig.emit("assistant", a_txt)
                        if self._memory:
                            try:
                                self._memory.remember("assistant", a_txt)
                            except Exception:
                                pass
                self.acting_changed_sig.emit(False)
                if not self._paused:
                    self.state_sig.emit("listening")
