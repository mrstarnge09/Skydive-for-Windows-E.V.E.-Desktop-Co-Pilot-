# Skydive for Windows (`E.V.E.`)

![Skydive for Windows](assets/skydive_linkedin_cover.png)

A Windows 11 desktop AI co-pilot modeled after **Skydive on macOS**—combining **real-time screen video streaming**, **full-duplex voice & text control**, a **draggable top-center floating pill**, **transparent click-through visual annotations**, **DPI-aware Win32 automation**, and **instant human override**.

---

## Features

- **Top-Center Floating Pill (`Ctrl + Space`)**
  - Frameless, translucent dark-glass capsule anchored at the top-center of your primary display (draggable anywhere on screen) plus a Windows system tray icon.
  - Voice-reactive animated orb, live mic & screen-share toggles, inline prompt bar, prominent **Stop** button, collapsible transcript/action drawer, and a Settings modal.
  - Excluded from screen capture (`WDA_EXCLUDEFROMCAPTURE`) so the AI sees your underlying apps unobstructed.

- **Real-Time Multimodal Stream (`gemini-4-live`)**
  - Streams continuous desktop frames (`mss` JPEG with `blake2b` frame deduplication) and 40ms 16kHz mono PCM mic audio over a bidirectional WebSocket (`BidiGenerateContent`) with `contextWindowCompression`, `sessionResumption`, and `NON_BLOCKING` function tools.
  - Streams 24kHz voice responses back via `PySide6.QtMultimedia` with instant **barge-in** interruption—no `pyaudio` dependency required.
  - Triggers immediate post-action screen captures and reports `screen_changed` pixel-diff feedback so the model knows immediately if an action missed or hit.

- **Windows UI Automation + Visual Hybrid Targeting**
  - Combines live vision coordinates with `.NET UIAutomationClient` (`inspect_ui_elements`, `click_element`) to resolve exact foreground control bounds and IDs without heavy COM dependencies.

- **Background Mail Notifications (IMAP + Windows Credential Manager)**
  - Monitors incoming mail (`Gmail`, `Outlook / Office 365`, `Yahoo`, `iCloud`, or custom IMAP SSL) in the background, stores App Passwords securely in **Windows Credential Manager** (or `SKYDIVE_MAIL_PASSWORD`), displays live Windows tray toast alerts + a `Mail` badge on the pill + optional screen banners, and lets you ask Skydive to check unread emails via `check_mail`.

- **Extensible Multi-App Plugin System + Interactive Guides (`plugins/`)**
  - Ships with built-in plugins and visual **Guide** playbooks across **Mail**, **Web Browsers** (Chrome/Edge/Firefox/Brave), **Dev Tools** (VS Code/Windows Terminal/Git), **Windows 11 System** (Settings deep-links, Explorer, media keys), **Office & Notes** (Excel/Word/notes), and **Comms & Media** (Spotify/Discord/Teams/Slack/WhatsApp/Zoom).
  - Access any guide or quick action in 1 click via the **`Apps`** button on the pill, or drop custom `.py` plugins into `plugins/`.

- **Three Operating Modes (`Auto` · `Act` · `Guide`)**
  - **`Auto`**: Automatically chooses between acting directly on your desktop or guiding you visually when you ask how/where to do something.
  - **`Act`**: Executes mouse clicks, drags, scrolls, Unicode text entry, hotkeys, and app launching directly via Win32 `SendInput`.
  - **`Guide`**: Strictly read-only on mouse/keyboard; draws highlights, step badges, circles, directional arrows, and bottom-center instruction banners on your screen to walk you through workflows.

- **Click-Through Visual Overlay HUD**
  - Transparent, always-on-top, click-through PySide6 overlay (`WS_EX_TRANSPARENT | WS_EX_NOACTIVATE`) rendering glowing highlight boxes, step badges, target circles, pointer arrows, live click ripples, and an active screen-edge halo.

- **Safety Interlocks & Instant Human Override**
  - **Double-`Esc` Emergency Abort**: Press `Esc` twice within `0.85s` anywhere in Windows to immediately halt actions, clear overlays, and stop audio.
  - **Physical Input Yield**: Moving your physical mouse or pressing keys while Skydive is acting immediately pauses automation and hands control back to you.
  - **Command & Hotkey Guardrails**: Blocks destructive commands (e.g., `rm -rf`, `del /s`, `format`, `Remove-Item -Recurse`) and sensitive shortcuts (`Alt+F4`, `Ctrl+Alt+Del`).

---

## Architecture

```mermaid
flowchart LR
    U["User (Voice / Text / Hotkeys)"] --> P["Floating Pill UI (skydive.pill)"]
    U --> M["Override Monitor (Esc x2 / Mouse / Keys)"]
    P <--> A["QtMultimedia Audio (skydive.audio)"]
    P <--> L["Live Multimodal Client (skydive.live_client)"]
    A <--> L
    L <--> G["Gemini Live WebSocket (gemini-4-live)"]
    L --> W["DPI-Aware Win32 Engine (skydive.win32)"]
    L --> O["Click-Through Overlay (skydive.overlay)"]
    L --> DB["SQLite Memory (skydive.memory)"]
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full folder layout.

---

## Getting Started

### Prerequisites

- **OS:** Windows 10 / 11 (64-bit)
- **Python:** Python 3.10+
- **API Key:** A Gemini API key set in `GEMINI_API_KEY` (see `.env.example`)

### Installation

```powershell
git clone https://github.com/mrstarnge09/Skydive-for-Windows-E.V.E.-Desktop-Co-Pilot-.git
cd Skydive-for-Windows-E.V.E.-Desktop-Co-Pilot-
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e .
```

Set your Gemini API key once in Windows Environment Variables (never commit keys to the repo):

```powershell
setx GEMINI_API_KEY "your_api_key"
```

Close and reopen your terminal after running `setx`.

### Run

Double-click **`main.bat`** (or **`scripts\start_skydive.bat`**), or run from PowerShell:

```powershell
skydive
# or without editable install:
$env:PYTHONPATH="src"; python -m skydive
```

---

## Controls & Shortcuts

| Control | Behavior |
| --- | --- |
| **`Ctrl + Space`** | Summon or hide the top-center Skydive pill from anywhere |
| **`Enter`** (in pill input) | Send typed instruction immediately |
| **`Mic` button** | Toggle continuous 16kHz voice streaming |
| **`Screen` button** | Toggle live screen frame streaming |
| **`Stop` button** | Stop current session/action and clear overlays |
| **`Esc` × 2** (within `0.85s`) | Global emergency abort |
| **Move mouse / Type** (while acting) | Instant human override & pause |

---

## Running Tests

```powershell
python tests/test_skydive.py
```
