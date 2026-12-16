Skydive for Windows (E.V.E.)

A Windows 11 desktop AI co-pilot modeled after Skydive on macOS—combining real-time screen video streaming, full-duplex voice & text control, a draggable top-center floating pill, transparent click-through visual annotations, DPI-aware Win32 automation, and instant human override.

Features

Top-Center Floating Pill (Ctrl + Space)

Frameless, translucent dark-glass capsule anchored at the top-center of your primary display (draggable anywhere on screen) plus a Windows system tray icon.
Voice-reactive animated orb, live mic & screen-share toggles, inline prompt bar, prominent Stop button, collapsible transcript/action drawer, and a Settings modal (skydive_config.json).
Excluded from screen capture (WDA_EXCLUDEFROMCAPTURE) so the AI sees your underlying apps unobstructed.

Real-Time Multimodal Stream (gemini-4-live)

Streams continuous desktop frames (mss JPEG) and 16kHz mono PCM microphone audio over a bidirectional WebSocket (BidiGenerateContent).
Streams 24kHz voice responses back via PySide6.QtMultimedia with instant barge-in interruption—no pyaudio dependency required.
Triggers immediate post-action screen captures so the model sees UI updates right after every click or keystroke.

Three Operating Modes (Auto · Act · Guide)

Auto: Automatically chooses between acting directly on your desktop or guiding you visually when you ask how/where to do something.
Act: Executes mouse clicks, drags, scrolls, Unicode text entry, hotkeys, and app launching directly via Win32 SendInput.
Guide: Strictly read-only on mouse/keyboard; draws highlights, step badges, circles, directional arrows, and bottom-center instruction banners on your screen to walk you through workflows.

Click-Through Visual Overlay HUD

Transparent, always-on-top, click-through PySide6 overlay (WS_EX_TRANSPARENT | WS_EX_NOACTIVATE) rendering:
Glowing highlight boxes with optional step numbers (1, 2, 3)
Pulsing target circles and directional pointer arrows
Live click/hover ripples and a subtle active screen-edge halo

Safety Interlocks & Instant Human Override

Double-Esc Emergency Abort: Press Esc twice within 0.85s anywhere in Windows to immediately halt actions, clear overlays, and stop audio.
Physical Input Yield: Moving your physical mouse or pressing keys while Skydive is acting immediately pauses automation and hands control back to you.
Command & Hotkey Guardrails: Blocks destructive commands (e.g., rm -rf, del /s, format, Remove-Item -Recurse) and sensitive shortcuts (Alt+F4, Ctrl+Alt+Del).
Architecture
Getting Started
Prerequisites
OS: Windows 10 / 11 (64-bit)
Python: Python 3.10+ (tested on 3.14.0b2 with PySide6)
API Key: A Gemini API key set in GEMINI_API_KEY
Installation
powershell
git clone <your-repo-url> D:\eve
cd D:\eve
pip install -r requirements.txt

Set your Gemini API key once in Windows Environment Variables (never commit keys to the repo):

powershell
setx GEMINI_API_KEY "your_api_key"

Close and reopen your terminal after running setx.

Run

Double-click main.bat or start_skydive.bat, or launch directly:

powershell
python skydive_app.py
Controls & Shortcuts
Control	Behavior
Ctrl + Space	Summon or hide the top-center Skydive pill from anywhere
Enter (in pill input)	Send typed instruction immediately
Mic button	Toggle continuous 16kHz voice streaming
Screen button	Toggle live screen frame streaming
Stop button	Stop current session/action and clear overlays
Esc × 2 (within 0.85s)	Global emergency abort
Move mouse / Type (while acting)	Instant human override & pause
Available Live Tools
Desktop Control (Act / Auto): click, move_cursor, drag, scroll, type_text, press_key, hotkey, open_app, focus_window, list_windows, wait_seconds
Visual Guidance (Guide / Auto): highlight_box, circle_target, arrow_to, show_guide_banner, clear_annotations
Lifecycle: task_complete
Project Structure
Module	Purpose
skydive_app.py	System tray host, Ctrl+Space RegisterHotKey filter, and subsystem wiring
skydive_pill.py	Top-center floating capsule UI, animated orb, activity drawer, and Settings dialog
skydive_overlay.py	Full-monitor transparent click-through annotation & edge-halo HUD
skydive_live_client.py	WebSocket live video/audio streaming client and 17-tool dispatcher
skydive_win32.py	Per-monitor DPI awareness, screen capture, SendInput actions, and override monitor
skydive_audio.py	PySide6.QtMultimedia full-duplex 16kHz input / 24kHz output audio engine
main.bat, start_skydive.bat	Windows launchers
eve_memory.py, eve_safety.py	SQLite conversation/action memory and safety pattern guardrails
test_skydive.py, test_eve_pipeline.py	Unit and integration test suites
Running Tests
powershell
python test_skydive.py
python test_eve_pipeline.py
