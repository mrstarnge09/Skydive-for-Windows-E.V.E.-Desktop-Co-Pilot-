# -*- coding: utf-8 -*-
r"""
Skydive for Windows — Extensible Multi-App Plugin System & Visual Guide Playbooks
PACKAGE: skydive.plugins
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

from .paths import DATA_DIR, REPO_ROOT

PLUGINS_DIR = REPO_ROOT / "plugins"
NOTES_DIR = DATA_DIR / "notes"

MS_SETTINGS_PAGES: Dict[str, str] = {
    "display": "ms-settings:display",
    "sound": "ms-settings:sound",
    "audio": "ms-settings:sound",
    "bluetooth": "ms-settings:bluetooth",
    "wifi": "ms-settings:network-wifi",
    "network": "ms-settings:network-status",
    "windowsupdate": "ms-settings:windowsupdate",
    "update": "ms-settings:windowsupdate",
    "apps": "ms-settings:appsfeatures",
    "defaultapps": "ms-settings:defaultapps",
    "startup": "ms-settings:startupapps",
    "privacy": "ms-settings:privacy",
    "notifications": "ms-settings:notifications",
    "power": "ms-settings:powersleep",
    "storage": "ms-settings:storagesense",
    "accounts": "ms-settings:yourinfo",
    "personalization": "ms-settings:personalization",
}

APP_EXECUTABLE_MAP: Dict[str, List[str]] = {
    "chrome": ["cmd.exe", "/c", "start", "", "chrome"],
    "edge": ["cmd.exe", "/c", "start", "", "msedge"],
    "firefox": ["cmd.exe", "/c", "start", "", "firefox"],
    "vscode": ["cmd.exe", "/c", "start", "", "code"],
    "code": ["cmd.exe", "/c", "start", "", "code"],
    "terminal": ["wt.exe"],
    "powershell": ["powershell.exe"],
    "explorer": ["explorer.exe"],
    "notepad": ["notepad.exe"],
    "calc": ["calc.exe"],
    "calculator": ["calc.exe"],
    "excel": ["cmd.exe", "/c", "start", "", "excel"],
    "word": ["cmd.exe", "/c", "start", "", "winword"],
    "powerpoint": ["cmd.exe", "/c", "start", "", "powerpnt"],
    "outlook": ["cmd.exe", "/c", "start", "", "outlook"],
    "spotify": ["cmd.exe", "/c", "start", "", "spotify:"],
    "discord": ["cmd.exe", "/c", "start", "", "discord:"],
    "teams": ["cmd.exe", "/c", "start", "", "msteams:"],
    "slack": ["cmd.exe", "/c", "start", "", "slack:"],
    "whatsapp": ["cmd.exe", "/c", "start", "", "whatsapp:"],
    "zoom": ["cmd.exe", "/c", "start", "", "zoommtg:"],
}


@dataclass
class GuideStep:
    title: str
    instruction: str
    hint_control: str = ""
    shortcut: str = ""


@dataclass
class AppGuidePlaybook:
    guide_id: str
    app_name: str
    summary: str
    steps: List[GuideStep] = field(default_factory=list)


@dataclass
class PluginAction:
    name: str
    description: str
    read_only: bool
    handler: Callable[[Dict[str, Any]], Dict[str, Any]]


@dataclass
class SkydivePlugin:
    plugin_id: str
    name: str
    description: str
    apps: List[str] = field(default_factory=list)
    actions: Dict[str, PluginAction] = field(default_factory=dict)
    guides: Dict[str, AppGuidePlaybook] = field(default_factory=dict)

    def add_action(
        self,
        name: str,
        description: str,
        handler: Callable[[Dict[str, Any]], Dict[str, Any]],
        read_only: bool = False,
    ) -> None:
        self.actions[name] = PluginAction(
            name=name,
            description=description,
            read_only=read_only,
            handler=handler,
        )

    def add_guide(self, playbook: AppGuidePlaybook) -> None:
        self.guides[playbook.guide_id] = playbook


class PluginRegistry:
    """Central registry of multi-app plugins, actions, and visual Guide playbooks."""

    def __init__(self, controller=None, mail_watcher=None):
        self.controller = controller
        self.mail_watcher = mail_watcher
        self.plugins: Dict[str, SkydivePlugin] = {}
        self._register_builtin_plugins()
        self.load_custom_plugins()

    def register(self, plugin: SkydivePlugin) -> None:
        self.plugins[plugin.plugin_id] = plugin

    def list_summary(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for pid, p in self.plugins.items():
            out.append(
                {
                    "plugin_id": pid,
                    "name": p.name,
                    "description": p.description,
                    "apps": p.apps,
                    "actions": [
                        {"name": a.name, "description": a.description, "read_only": a.read_only}
                        for a in p.actions.values()
                    ],
                    "guides": [
                        {"guide_id": g.guide_id, "app_name": g.app_name, "summary": g.summary}
                        for g in p.guides.values()
                    ],
                }
            )
        return out

    def list_all_guides(self) -> List[AppGuidePlaybook]:
        guides: List[AppGuidePlaybook] = []
        for p in self.plugins.values():
            guides.extend(p.guides.values())
        return guides

    def find_guide(self, query: str) -> Optional[AppGuidePlaybook]:
        q = query.strip().lower()
        if not q:
            return None
        # Exact guide_id match first
        for p in self.plugins.values():
            if q in p.guides:
                return p.guides[q]
        # Partial match on guide_id, app_name, summary, or plugin apps
        for p in self.plugins.values():
            for g in p.guides.values():
                hay = f"{g.guide_id} {g.app_name} {g.summary}".lower()
                if q in hay or any(q in a.lower() for a in p.apps):
                    return g
        return None

    def execute_action(
        self, plugin_id: str, action_name: str, params: Optional[Dict[str, Any]] = None, guide_only: bool = False
    ) -> Dict[str, Any]:
        plugin = self.plugins.get(plugin_id)
        if not plugin:
            return {"ok": False, "error": f"Unknown plugin {plugin_id!r}. Call list_plugins to see installed plugins."}
        act = plugin.actions.get(action_name)
        if not act:
            avail = list(plugin.actions.keys())
            return {"ok": False, "error": f"Unknown action {action_name!r} in plugin {plugin_id!r}. Available: {avail}"}
        if guide_only and not act.read_only:
            return {
                "ok": False,
                "error": f"Action '{plugin_id}.{action_name}' modifies desktop/app state and is blocked in Guide mode.",
            }
        try:
            return act.handler(params or {})
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def load_custom_plugins(self, directory: Path = PLUGINS_DIR) -> int:
        """Load any user Python plugin modules (`*.py` without leading `_`) defining `register(registry)`."""
        if not directory.is_dir():
            return 0
        loaded = 0
        for path in sorted(directory.glob("*.py")):
            if path.name.startswith("_"):
                continue
            try:
                mod_name = f"skydive_user_plugin_{path.stem}"
                spec = importlib.util.spec_from_file_location(mod_name, str(path))
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    reg_fn = getattr(mod, "register", None)
                    if callable(reg_fn):
                        reg_fn(self)
                        loaded += 1
            except Exception:
                continue
        return loaded

    # --- Built-in Multi-App Plugins ---
    def _register_builtin_plugins(self) -> None:
        self.register(self._build_mail_plugin())
        self.register(self._build_browser_plugin())
        self.register(self._build_devtools_plugin())
        self.register(self._build_windows_system_plugin())
        self.register(self._build_office_notes_plugin())
        self.register(self._build_comms_media_plugin())

    def _build_mail_plugin(self) -> SkydivePlugin:
        p = SkydivePlugin(
            plugin_id="mail",
            name="Mail Notifier & Inbox",
            description="Check unread emails via IMAP and guide Gmail / Outlook inbox workflows.",
            apps=["Gmail", "Outlook", "Mail", "Thunderbird"],
        )

        def check_mail(params: Dict[str, Any]) -> Dict[str, Any]:
            if not self.mail_watcher:
                return {"ok": False, "error": "Mail watcher is not initialized."}
            if not self.mail_watcher.email_addr or not self.mail_watcher.host:
                return {
                    "ok": False,
                    "error": "Mail notifications are not configured yet. Open Settings -> Mail Alerts to set email and App Password.",
                }
            limit = max(1, min(10, int(params.get("limit", 5))))
            msgs = self.mail_watcher.get_recent_unread(limit=limit)
            if not self.mail_watcher.last_check_ok:
                return {
                    "ok": False,
                    "error": self.mail_watcher.last_error or "IMAP mail login failed.",
                    "hint": (
                        "Tell the user IMAP authentication failed (Gmail needs 2-Step Verification and a "
                        "16-char Google App Password in Settings -> Mail Alerts). If they want to view emails "
                        "right now in Chrome, use open_url or plugin mail.open_webmail."
                    ),
                }
            return {
                "ok": True,
                "count": len(msgs),
                "messages": [
                    {
                        "uid": m.uid,
                        "from": m.sender,
                        "email": m.sender_email,
                        "subject": m.subject,
                        "date": m.date,
                        "snippet": m.snippet,
                    }
                    for m in msgs
                ],
            }

        def search_mail(params: Dict[str, Any]) -> Dict[str, Any]:
            if not self.mail_watcher:
                return {"ok": False, "error": "Mail watcher is not initialized."}
            if not self.mail_watcher.email_addr or not self.mail_watcher.host:
                return {
                    "ok": False,
                    "error": "Mail notifications are not configured yet.",
                    "webmail_url": f"https://mail.google.com/mail/u/0/#search/{quote(str(params.get('query', '')).strip())}",
                }
            query = str(params.get("query", "")).strip()
            limit = max(1, min(10, int(params.get("limit", 5))))
            msgs = self.mail_watcher.search_messages(query=query, limit=limit)
            if not self.mail_watcher.last_check_ok:
                return {
                    "ok": False,
                    "error": self.mail_watcher.last_error or "IMAP mail search failed.",
                    "webmail_url": f"https://mail.google.com/mail/u/0/#search/{quote(query)}" if query else "https://mail.google.com/mail/u/0/#inbox",
                    "hint": "IMAP login failed. Offer to fix Settings -> Mail Alerts with an App Password or use open_url on webmail_url.",
                }
            return {
                "ok": True,
                "query": query,
                "count": len(msgs),
                "messages": [
                    {
                        "uid": m.uid,
                        "from": m.sender,
                        "email": m.sender_email,
                        "subject": m.subject,
                        "date": m.date,
                        "snippet": m.snippet,
                    }
                    for m in msgs
                ],
            }

        def open_webmail(params: Dict[str, Any]) -> Dict[str, Any]:
            provider = str(params.get("provider", "gmail")).strip().lower()
            query = str(params.get("query", "")).strip()
            if "outlook" in provider or "live" in provider:
                url = f"https://outlook.live.com/mail/0/?search={quote(query)}" if query else "https://outlook.live.com/mail/0/"
            else:
                url = f"https://mail.google.com/mail/u/0/#search/{quote(query)}" if query else "https://mail.google.com/mail/u/0/#inbox"
            webbrowser.open(url)
            return {"ok": True, "opened_url": url}

        def mail_status(_params: Dict[str, Any]) -> Dict[str, Any]:
            if not self.mail_watcher:
                return {"ok": False, "configured": False}
            return {
                "ok": True,
                "enabled": self.mail_watcher.enabled,
                "email": self.mail_watcher.email_addr,
                "host": self.mail_watcher.host,
                "folder": self.mail_watcher.folder,
                "poll_sec": self.mail_watcher.poll_sec,
            }

        p.add_action("check_mail", "Fetch recent unread emails from configured IMAP inbox.", check_mail, read_only=True)
        p.add_action("search_mail", "Search configured IMAP mailbox by keyword (query, limit).", search_mail, read_only=True)
        p.add_action("open_webmail", "Open Gmail or Outlook Web directly in the default browser (optional query).", open_webmail, read_only=False)
        p.add_action("mail_status", "Return current mail watcher configuration status.", mail_status, read_only=True)
        p.add_guide(
            AppGuidePlaybook(
                guide_id="mail_setup",
                app_name="Mail & Gmail / Outlook Setup",
                summary="Set up live incoming mail alerts inside Skydive.",
                steps=[
                    GuideStep("Open Skydive Settings", "Click the gear icon (⚙) on the right side of the Skydive pill.", "Settings"),
                    GuideStep("Select Mail Alerts tab", "Switch to the 'Mail Alerts' tab and check 'Enable Mail Notifications'.", "Mail Alerts"),
                    GuideStep("Enter Email & App Password", "Pick Gmail/Outlook, enter your email, and paste an App Password (stored encrypted in Windows Credential Manager).", "App Password"),
                    GuideStep("Test & Save", "Click 'Test Mail Connection', then OK to start background polling."),
                ],
            )
        )
        return p

    def _build_browser_plugin(self) -> SkydivePlugin:
        p = SkydivePlugin(
            plugin_id="browser",
            name="Web Browsers",
            description="Open URLs, control tabs/find/downloads, and visually guide Chrome, Edge, Firefox, or Brave.",
            apps=["Chrome", "Edge", "Firefox", "Brave", "Browser"],
        )

        def open_url(params: Dict[str, Any]) -> Dict[str, Any]:
            raw = str(params.get("url", "")).strip()
            if not raw:
                return {"ok": False, "error": "Missing 'url'."}
            if not re.match(r"^https?://", raw, flags=re.IGNORECASE):
                raw = "https://" + raw.lstrip("/")
            parsed = urlparse(raw)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                return {"ok": False, "error": f"Invalid HTTP/HTTPS URL: {raw!r}"}
            webbrowser.open(raw)
            return {"ok": True, "opened_url": raw}

        def browser_shortcut(params: Dict[str, Any]) -> Dict[str, Any]:
            if not self.controller:
                return {"ok": False, "error": "Input controller unavailable."}
            cmd = str(params.get("command", "")).strip().lower()
            keymap = {
                "new_tab": ["ctrl", "t"],
                "close_tab": ["ctrl", "w"],
                "reopen_tab": ["ctrl", "shift", "t"],
                "address_bar": ["ctrl", "l"],
                "find": ["ctrl", "f"],
                "history": ["ctrl", "h"],
                "downloads": ["ctrl", "j"],
                "reload": ["f5"],
                "next_tab": ["ctrl", "tab"],
            }
            keys = keymap.get(cmd)
            if not keys:
                return {"ok": False, "error": f"Unknown command {cmd!r}. Allowed: {list(keymap.keys())}"}
            ok, msg = self.controller.hotkey(keys) if len(keys) > 1 else self.controller.press_key(keys[0])
            return {"ok": ok, "message": msg}

        p.add_action("open_url", "Open an http/https URL in the default browser.", open_url, read_only=False)
        p.add_action("browser_shortcut", "Trigger safe browser navigation shortcut (new_tab, find, address_bar, etc.).", browser_shortcut, read_only=False)
        p.add_guide(
            AppGuidePlaybook(
                guide_id="browser",
                app_name="Chrome / Edge / Browser",
                summary="Navigate tabs, search pages, inspect DevTools, or manage downloads.",
                steps=[
                    GuideStep("Focus Address Bar", "Press Ctrl+L (or click the top URL bar) to type a search or site.", "Address and search bar", "Ctrl+L"),
                    GuideStep("Open or Switch Tabs", "Press Ctrl+T for a new tab or Ctrl+Tab to cycle tabs.", "New Tab", "Ctrl+T"),
                    GuideStep("Find Text on Page", "Press Ctrl+F to highlight matching words on any page.", "Find", "Ctrl+F"),
                    GuideStep("View Downloads / DevTools", "Press Ctrl+J for Downloads or F12 for Developer Tools.", "Downloads", "Ctrl+J"),
                ],
            )
        )
        return p

    def _build_devtools_plugin(self) -> SkydivePlugin:
        p = SkydivePlugin(
            plugin_id="devtools",
            name="Developer & Terminal Tools",
            description="Inspect Git status, launch VS Code/Terminal, and guide IDE & CLI workflows.",
            apps=["VS Code", "Visual Studio Code", "Windows Terminal", "PowerShell", "Git", "CMD"],
        )

        def git_status(params: Dict[str, Any]) -> Dict[str, Any]:
            repo_path = str(params.get("repo_path", "")).strip() or str(REPO_ROOT)
            path_obj = Path(repo_path)
            if not path_obj.is_dir():
                return {"ok": False, "error": f"Directory not found: {repo_path}"}
            res = subprocess.run(
                ["git", "-C", str(path_obj), "status", "-sb"],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if res.returncode != 0:
                return {"ok": False, "error": res.stderr.strip() or "Not a git repository."}
            log = subprocess.run(
                ["git", "-C", str(path_obj), "log", "-n", "3", "--oneline"],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return {
                "ok": True,
                "repo_path": str(path_obj),
                "status": res.stdout.strip(),
                "recent_commits": log.stdout.strip().splitlines(),
            }

        def launch_dev_app(params: Dict[str, Any]) -> Dict[str, Any]:
            app = str(params.get("app", "vscode")).strip().lower()
            cmd = APP_EXECUTABLE_MAP.get(app)
            if not cmd:
                return {"ok": False, "error": f"Unsupported dev app {app!r}"}
            subprocess.Popen(cmd)
            return {"ok": True, "launched": app}

        p.add_action("git_status", "Read git branch, modified files, and last 3 commits for a folder.", git_status, read_only=True)
        p.add_action("launch_dev_app", "Launch vscode, terminal, or powershell.", launch_dev_app, read_only=False)
        p.add_guide(
            AppGuidePlaybook(
                guide_id="vscode",
                app_name="VS Code",
                summary="Navigate files, run commands, toggle terminal, and manage Git in VS Code.",
                steps=[
                    GuideStep("Quick Open File", "Press Ctrl+P and type any filename to jump straight to it.", "Quick Open", "Ctrl+P"),
                    GuideStep("Command Palette", "Press Ctrl+Shift+P to search any VS Code setting or extension action.", "Command Palette", "Ctrl+Shift+P"),
                    GuideStep("Toggle Integrated Terminal", "Press Ctrl+` (backtick) to open or hide the bottom terminal.", "Terminal", "Ctrl+`"),
                    GuideStep("Source Control / Git", "Press Ctrl+Shift+G to review diffs, stage changes, and commit.", "Source Control", "Ctrl+Shift+G"),
                ],
            )
        )
        p.add_guide(
            AppGuidePlaybook(
                guide_id="terminal",
                app_name="Windows Terminal & PowerShell",
                summary="Manage tabs, split panes, and navigate directories safely.",
                steps=[
                    GuideStep("Open New Tab", "Press Ctrl+Shift+T to open another shell tab.", "New tab", "Ctrl+Shift+T"),
                    GuideStep("Split Pane Side-by-Side", "Press Alt+Shift+= to split your terminal horizontally.", "Split", "Alt+Shift+="),
                    GuideStep("Clear or Search Output", "Run `cls` to clear, or Ctrl+Shift+F to search terminal output.", "Find", "Ctrl+Shift+F"),
                ],
            )
        )
        return p

    def _build_windows_system_plugin(self) -> SkydivePlugin:
        p = SkydivePlugin(
            plugin_id="windows_system",
            name="Windows 11 System & Files",
            description="Open Windows Settings pages, reveal user folders, trigger media keys, and guide Explorer/Settings.",
            apps=["Windows Settings", "Settings", "File Explorer", "Explorer", "Snipping Tool", "Task Manager"],
        )

        def open_settings(params: Dict[str, Any]) -> Dict[str, Any]:
            page = str(params.get("page", "display")).strip().lower().replace(" ", "")
            uri = MS_SETTINGS_PAGES.get(page)
            if not uri:
                return {"ok": False, "error": f"Unknown settings page {page!r}. Valid: {sorted(MS_SETTINGS_PAGES.keys())}"}
            if os.name == "nt":
                os.startfile(uri)  # noqa: S606
            return {"ok": True, "opened": uri}

        def open_folder(params: Dict[str, Any]) -> Dict[str, Any]:
            folder = str(params.get("folder", "downloads")).strip().lower()
            home = Path.home()
            mapping = {
                "downloads": home / "Downloads",
                "documents": home / "Documents",
                "desktop": home / "Desktop",
                "pictures": home / "Pictures",
                "home": home,
            }
            target = mapping.get(folder)
            if not target or not target.exists():
                return {"ok": False, "error": f"Folder not found: {folder!r}"}
            if os.name == "nt":
                os.startfile(str(target))  # noqa: S606
            return {"ok": True, "opened": str(target)}

        def media_key(params: Dict[str, Any]) -> Dict[str, Any]:
            if not self.controller:
                return {"ok": False, "error": "Input controller unavailable."}
            cmd = str(params.get("command", "play_pause")).strip().lower()
            vk_alias = {
                "play_pause": "playpause",
                "mute": "volumemute",
                "vol_up": "volumeup",
                "vol_down": "volumedown",
            }.get(cmd)
            if not vk_alias:
                return {"ok": False, "error": "command must be play_pause, mute, vol_up, or vol_down."}
            ok, msg = self.controller.press_key(vk_alias)
            return {"ok": ok, "message": msg}

        p.add_action("open_settings", "Open a Windows Settings page (display, sound, bluetooth, wifi, windowsupdate, apps, etc.).", open_settings, read_only=False)
        p.add_action("open_folder", "Open a standard user folder (downloads, documents, desktop, pictures).", open_folder, read_only=False)
        p.add_action("media_key", "Control system audio playback or volume (play_pause, mute, vol_up, vol_down).", media_key, read_only=False)
        p.add_guide(
            AppGuidePlaybook(
                guide_id="settings",
                app_name="Windows 11 Settings",
                summary="Adjust Display scaling, Sound devices, Bluetooth, or Windows Update.",
                steps=[
                    GuideStep("Open System / Display", "Use the left sidebar ('System') and click 'Display' for resolution and DPI scale.", "Display"),
                    GuideStep("Check Sound Input / Output", "Click 'Sound' to pick your default microphone and speaker devices.", "Sound"),
                    GuideStep("Manage Bluetooth & Devices", "Click 'Bluetooth & devices' in the left sidebar to pair headsets or mice.", "Bluetooth & devices"),
                ],
            )
        )
        p.add_guide(
            AppGuidePlaybook(
                guide_id="explorer",
                app_name="File Explorer",
                summary="Navigate folders, rename files, and copy paths quickly.",
                steps=[
                    GuideStep("Focus Path Bar", "Press Ctrl+L to highlight the current folder path or jump to a path.", "Address bar", "Ctrl+L"),
                    GuideStep("Create New Folder", "Press Ctrl+Shift+N to create a new folder immediately.", "New folder", "Ctrl+Shift+N"),
                    GuideStep("Copy File Path", "Select any file and press Ctrl+Shift+C to copy its full path.", "Copy as path", "Ctrl+Shift+C"),
                ],
            )
        )
        return p

    def _build_office_notes_plugin(self) -> SkydivePlugin:
        p = SkydivePlugin(
            plugin_id="office_notes",
            name="Office & Quick Notes",
            description="Save quick markdown/text notes and guide Excel, Word, and Notepad workflows.",
            apps=["Excel", "Word", "PowerPoint", "Notepad", "Calculator"],
        )

        def save_note(params: Dict[str, Any]) -> Dict[str, Any]:
            text = str(params.get("text", "")).strip()
            if not text:
                return {"ok": False, "error": "Note text is empty."}
            raw_name = re.sub(r"[^a-zA-Z0-9_-]", "_", str(params.get("filename", "quick_note"))).strip("_") or "quick_note"
            NOTES_DIR.mkdir(parents=True, exist_ok=True)
            out = NOTES_DIR / f"{raw_name}.txt"
            with out.open("a", encoding="utf-8") as f:
                f.write(text + "\n")
            return {"ok": True, "saved_path": str(out)}

        p.add_action("save_note", "Append text to a local note file under data/notes/.", save_note, read_only=False)
        p.add_guide(
            AppGuidePlaybook(
                guide_id="excel",
                app_name="Microsoft Excel",
                summary="Filter tables, build quick AutoSum formulas, and create PivotTables.",
                steps=[
                    GuideStep("Convert Range to Table", "Click inside your data and press Ctrl+T to turn it into a filterable table.", "Table", "Ctrl+T"),
                    GuideStep("AutoSum Column", "Select the cell below a numeric column and press Alt+= for an instant SUM.", "AutoSum", "Alt+="),
                    GuideStep("Toggle Filters", "Press Ctrl+Shift+L on the header row to add or clear column filters.", "Filter", "Ctrl+Shift+L"),
                ],
            )
        )
        p.add_guide(
            AppGuidePlaybook(
                guide_id="word",
                app_name="Microsoft Word",
                summary="Format headings, inspect navigation pane, and export clean PDFs.",
                steps=[
                    GuideStep("Open Navigation Pane", "Press Ctrl+F to search headings and jump across sections.", "Navigation", "Ctrl+F"),
                    GuideStep("Apply Headings", "Select a title line and press Ctrl+Alt+1 (Heading 1) or Ctrl+Alt+2.", "Styles", "Ctrl+Alt+1"),
                    GuideStep("Save / Export PDF", "Press F12 for Save As, then choose PDF in 'Save as type'.", "File", "F12"),
                ],
            )
        )
        return p

    def _build_comms_media_plugin(self) -> SkydivePlugin:
        p = SkydivePlugin(
            plugin_id="comms_media",
            name="Comms & Media Apps",
            description="Launch or focus Spotify, Discord, Microsoft Teams, Slack, WhatsApp, or Zoom with visual guides.",
            apps=["Spotify", "Discord", "Teams", "Slack", "WhatsApp", "Zoom"],
        )

        def launch_app(params: Dict[str, Any]) -> Dict[str, Any]:
            app = str(params.get("app", "")).strip().lower()
            if self.controller:
                ok, _ = self.controller.focus_window(app)
                if ok:
                    return {"ok": True, "focused": app}
            cmd = APP_EXECUTABLE_MAP.get(app)
            if not cmd:
                return {"ok": False, "error": f"Unsupported app {app!r}. Supported: spotify, discord, teams, slack, whatsapp, zoom."}
            subprocess.Popen(cmd)
            return {"ok": True, "launched": app}

        p.add_action("launch_app", "Focus or launch spotify, discord, teams, slack, whatsapp, or zoom.", launch_app, read_only=False)
        p.add_guide(
            AppGuidePlaybook(
                guide_id="comms",
                app_name="Teams / Zoom / Discord Audio & Share",
                summary="Check microphone mute, audio devices, and screen sharing safely.",
                steps=[
                    GuideStep("Check Mic Toggle", "Look at the bottom/top call bar for the Microphone icon before unmuting.", "Mute"),
                    GuideStep("Verify Audio Device", "Open the arrow next to Microphone/Audio Settings to confirm your headset or mic array.", "Audio settings"),
                    GuideStep("Share Specific Window", "Click Share and pick a single application window rather than your full screen for privacy.", "Share"),
                ],
            )
        )
        p.add_guide(
            AppGuidePlaybook(
                guide_id="spotify",
                app_name="Spotify",
                summary="Search tracks, control playback, and inspect your queue.",
                steps=[
                    GuideStep("Jump to Search", "Press Ctrl+K (or Ctrl+L) inside Spotify to search songs, albums, or playlists.", "Search", "Ctrl+K"),
                    GuideStep("Play / Pause", "Press Space when Spotify is focused, or use Skydive's media key action.", "Play", "Space"),
                ],
            )
        )
        return p
