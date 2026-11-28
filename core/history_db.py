"""
history_db.py - SQLite Conversion History & Library Database
PureVoice Studio - Native Desktop App

Enforces:
1. Thread-safe SQLite access with connection-level timeouts and context managers.
2. High-performance Write-Ahead Logging (WAL) mode and NORMAL synchronous writes.
3. Persistent tracking of conversion title, source, duration, output, format, file size, and timestamp.
4. CRUD operations supporting GUI library browsing, item deletion, and full library cleanup.
"""

import os
import sqlite3
import logging
from pathlib import Path
from typing import List, Dict, Any, Optional

logger = logging.getLogger("HistoryDB")


class HistoryDB:
    """
    Thread-safe SQLite Conversion History Manager.
    Stores and queries records of completed vocal extraction and video remux tasks.
    """

    def __init__(self, db_path: str = "history.db") -> None:
        self.db_path = str(db_path)
        self.init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """
        Creates and returns a new thread-safe SQLite connection with WAL mode enabled.
        """
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
        except Exception as e:
            logger.debug(f"Could not apply journal_mode/synchronous PRAGMAs: {e}")
        return conn

    def init_db(self) -> None:
        """
        Initializes the database schema and indexes idempotently.
        """
        if self.db_path != ":memory:":
            parent_dir = Path(self.db_path).resolve().parent
            parent_dir.mkdir(parents=True, exist_ok=True)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS conversions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    duration_sec REAL DEFAULT 0.0,
                    output_path TEXT NOT NULL,
                    output_format TEXT NOT NULL,
                    file_size_bytes INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_conversions_created 
                ON conversions(created_at DESC, id DESC);
            """)
            conn.commit()

    def add_record(
        self,
        title: str,
        source_type: str,
        source_path: str,
        duration_sec: float = 0.0,
        output_path: str = "",
        output_format: str = "mp3",
        file_size_bytes: int = 0
    ) -> int:
        """
        Inserts a new conversion record and returns the inserted primary key ID.
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO conversions (
                    title, source_type, source_path, duration_sec,
                    output_path, output_format, file_size_bytes
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(title),
                    str(source_type),
                    str(source_path),
                    float(duration_sec or 0.0),
                    str(output_path),
                    str(output_format).lower(),
                    int(file_size_bytes or 0)
                )
            )
            conn.commit()
            return int(cursor.lastrowid)

    def get_all_records(self) -> List[Dict[str, Any]]:
        """
        Retrieves all conversion records ordered by created_at DESC, id DESC.
        Returns a list of dictionaries matching table column names.
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM conversions ORDER BY created_at DESC, id DESC"
            )
            rows = cursor.fetchall()
            return [dict(row) for row in rows]

    def get_record_by_id(self, record_id: int) -> Optional[Dict[str, Any]]:
        """
        Retrieves a single conversion record by primary key ID, or None if not found.
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM conversions WHERE id = ?",
                (int(record_id),)
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def delete_record(self, record_id: int) -> bool:
        """
        Deletes a conversion record by primary key ID.
        Returns True if a record was deleted, False otherwise.
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM conversions WHERE id = ?",
                (int(record_id),)
            )
            conn.commit()
            return cursor.rowcount > 0

    def clear_all(self) -> bool:
        """
        Deletes all conversion records from the history table.
        Returns True on success.
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM conversions;")
            conn.commit()
            return True
