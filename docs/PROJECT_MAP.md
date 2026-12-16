# Project Map

## Entrypoints & UI

- `main.bat`, `start_skydive.bat` — Windows launchers starting `skydive_app.py`.
- `skydive_app.py` — system tray host, `Ctrl+Space` global hotkey (`RegisterHotKey`), and subsystem coordinator.
- `skydive_pill.py` — top-center floating capsule UI, voice-reactive orb, mode toggle, and Settings dialog.
- `skydive_overlay.py` — full-monitor transparent click-through visual annotation, arrow, ripple, and edge-halo HUD.

## Streaming, Audio & Desktop Control

- `skydive_live_client.py` — Gemini Live (`gemini-4-live`) bidirectional video/audio/tool-call client.
- `skydive_audio.py` — `PySide6.QtMultimedia` 16kHz mic input & 24kHz speaker output with instant barge-in flush.
- `skydive_win32.py` — per-monitor DPI awareness, normalized `0..1000` coordinate mapping, Win32 `SendInput`, and `Esc×2`/mouse override monitor.

## Support & Tests

- `eve_memory.py` — portable local SQLite conversation/action log.
- `eve_safety.py` — destructive command guardrails.
- `test_skydive.py` — unit and UI instantiation tests.
