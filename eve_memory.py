# -*- coding: utf-8 -*-
"""
Portable SQLite Episodic Memory Manager
"""

import json
import sqlite3
from datetime import datetime
from pathlib import Path

EVE_ROOT = Path(__file__).resolve().parent
DB_PATH = EVE_ROOT / "eve_voice_memory.sqlite3"


class EveMemoryManager:
    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.setup_database()

    def setup_database(self):
        """Creates the episodic memory table if it does not exist."""
        with self.conn:
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS memory (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT,
                    role TEXT,
                    content TEXT
                )
            """)

    def remember(self, role: str, content: str):
        """Logs a conversation turn or tool observation into SQLite."""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(content, (dict, list)):
            content = json.dumps(content)
        with self.conn:
            self.conn.execute(
                "INSERT INTO memory (timestamp, role, content) VALUES (?, ?, ?)",
                (timestamp, role, str(content)),
            )

    def search_memory(self, keyword: str) -> list:
        """Searches past memory logs for a specific keyword using SQL LIKE matching."""
        cursor = self.conn.cursor()
        cursor.execute(
            "SELECT id, timestamp, role, content FROM memory WHERE content LIKE ? ORDER BY id DESC",
            (f"%{keyword}%",),
        )
        return [
            {"id": row[0], "timestamp": row[1], "role": row[2], "content": row[3]}
            for row in cursor.fetchall()
        ]

    def export_to_json(self, export_file_path: Path = EVE_ROOT / "memory_export.json") -> Path:
        """Exports all episodic memory logs into a JSON file."""
        cursor = self.conn.cursor()
        cursor.execute("SELECT id, timestamp, role, content FROM memory ORDER BY id ASC")
        all_logs = [
            {"id": row[0], "timestamp": row[1], "role": row[2], "content": row[3]}
            for row in cursor.fetchall()
        ]
        export_file_path.write_text(json.dumps(all_logs, indent=2, ensure_ascii=False), encoding="utf-8")
        return export_file_path

    def close(self):
        if self.conn:
            self.conn.close()
