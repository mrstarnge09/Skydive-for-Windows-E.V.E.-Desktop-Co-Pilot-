# -*- coding: utf-8 -*-
"""
Portable SQLite episodic memory manager for Skydive for Windows.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Union

from .paths import DATA_DIR, DB_PATH


class EveMemoryManager:
    """Stores and searches conversation turns and tool observations in SQLite."""

    def __init__(self, db_path: Union[Path, str] = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.setup_database()

    def setup_database(self) -> None:
        with self.conn:
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS memory (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT,
                    role TEXT,
                    content TEXT
                )
            """)

    def remember(self, role: str, content: Union[str, dict, list]) -> None:
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(content, (dict, list)):
            content = json.dumps(content)
        with self.conn:
            self.conn.execute(
                "INSERT INTO memory (timestamp, role, content) VALUES (?, ?, ?)",
                (timestamp, role, str(content)),
            )

    def search_memory(self, keyword: str) -> list[dict]:
        cursor = self.conn.cursor()
        cursor.execute(
            "SELECT id, timestamp, role, content FROM memory WHERE content LIKE ? ORDER BY id DESC",
            (f"%{keyword}%",),
        )
        return [
            {"id": row[0], "timestamp": row[1], "role": row[2], "content": row[3]}
            for row in cursor.fetchall()
        ]

    def export_to_json(self, export_file_path: Path = DATA_DIR / "memory_export.json") -> Path:
        cursor = self.conn.cursor()
        cursor.execute("SELECT id, timestamp, role, content FROM memory ORDER BY id ASC")
        all_logs = [
            {"id": row[0], "timestamp": row[1], "role": row[2], "content": row[3]}
            for row in cursor.fetchall()
        ]
        export_file_path.write_text(json.dumps(all_logs, indent=2, ensure_ascii=False), encoding="utf-8")
        return export_file_path

    def close(self) -> None:
        if self.conn:
            self.conn.close()
