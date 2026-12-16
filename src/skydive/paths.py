# -*- coding: utf-8 -*-
"""
Runtime path resolution for Skydive for Windows.
"""

from __future__ import annotations

import os
from pathlib import Path

# src/skydive/paths.py -> repo root is 2 levels up when running from source checkout
_PKG_DIR = Path(__file__).resolve().parent
REPO_ROOT = _PKG_DIR.parent.parent if _PKG_DIR.parent.name == "src" else Path.cwd()

_env_data = os.environ.get("SKYDIVE_DATA_DIR", "").strip()
DATA_DIR = Path(_env_data) if _env_data else (REPO_ROOT / "data")
DATA_DIR.mkdir(parents=True, exist_ok=True)

CONFIG_PATH = DATA_DIR / "skydive_config.json"
DB_PATH = DATA_DIR / "eve_voice_memory.sqlite3"
LOG_PATH = DATA_DIR / "eve_actions.log"
