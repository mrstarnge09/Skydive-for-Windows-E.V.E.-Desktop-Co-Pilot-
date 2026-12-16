# Architecture & Module Map

## Repository Layout

```text
Skydive-for-Windows-E.V.E.-Desktop-Co-Pilot-/
├── .github/workflows/ci.yml   # Windows CI syntax + test check
├── assets/                    # Project visuals & LinkedIn cover
├── docs/                      # Architecture notes
├── scripts/                   # Helper Windows launch scripts
├── src/skydive/               # Core Python package
│   ├── __init__.py
│   ├── __main__.py            # `python -m skydive` entry point
│   ├── app.py                 # Tray host, Ctrl+Space RegisterHotKey & coordinator
│   ├── audio.py               # QtMultimedia 16kHz/24kHz full-duplex audio engine
│   ├── live_client.py         # Gemini Live WebSocket video/audio/tool dispatcher
│   ├── memory.py              # SQLite episodic memory log
│   ├── overlay.py             # Transparent click-through desktop annotation HUD
│   ├── paths.py               # Portable repo & runtime `data/` paths
│   ├── pill.py                # Top-center floating capsule UI & Settings dialog
│   ├── safety.py              # Destructive command & hotkey guardrails
│   └── win32.py               # Per-monitor DPI awareness, SendInput & override monitor
├── tests/
│   └── test_skydive.py        # Unit & PySide6 UI tests
├── .env.example               # Example environment configuration
├── .gitignore
├── LICENSE
├── main.bat                   # Root one-click Windows launcher
├── pyproject.toml             # PEP 621 package metadata & `skydive` entry point
├── README.md
└── requirements.txt
```

## Runtime Data

All runtime artifacts (`skydive_config.json`, `eve_voice_memory.sqlite3`, `eve_actions.log`) are stored under the gitignored `data/` folder (overridable via `SKYDIVE_DATA_DIR`), keeping the source tree clean.
