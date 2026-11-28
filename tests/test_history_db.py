"""
test_history_db.py - Unit and Integration Tests for HistoryDB
PureVoice Studio - Native Desktop App
"""

import os
import sys
import shutil
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.history_db import HistoryDB


class TestHistoryDB(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="pv_test_hdb_")
        self.db_path = os.path.join(self.test_dir, "test_history.db")
        self.history_db = HistoryDB(db_path=self.db_path)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        if os.path.exists(self.test_dir):
            shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_table_creation_and_schema(self):
        """Verify conversions table exists with exact column schema."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='conversions';")
        self.assertIsNotNone(cursor.fetchone(), "Table 'conversions' was not created")

        cursor.execute("PRAGMA table_info(conversions);")
        columns = {row[1]: row[2] for row in cursor.fetchall()}
        conn.close()

        expected_columns = {
            "id": "INTEGER",
            "title": "TEXT",
            "source_type": "TEXT",
            "source_path": "TEXT",
            "duration_sec": "REAL",
            "output_path": "TEXT",
            "output_format": "TEXT",
            "file_size_bytes": "INTEGER",
            "created_at": "TIMESTAMP",
        }
        for col_name, col_type in expected_columns.items():
            self.assertIn(col_name, columns, f"Missing column: {col_name}")
            self.assertIn(col_type, columns[col_name].upper(), f"Column {col_name} wrong type: {columns[col_name]}")

    def test_wal_mode_enabled(self):
        """Verify SQLite journal_mode is WAL and synchronous is NORMAL on connections."""
        # Check database file persists WAL mode across fresh connections
        raw_conn = sqlite3.connect(self.db_path)
        cursor = raw_conn.cursor()
        cursor.execute("PRAGMA journal_mode;")
        journal_mode = cursor.fetchone()[0].lower()
        self.assertEqual(journal_mode, "wal", f"Expected WAL mode, got {journal_mode}")
        raw_conn.close()

        # Check HistoryDB connection applies synchronous=NORMAL
        db_conn = self.history_db._get_connection()
        cursor = db_conn.cursor()
        cursor.execute("PRAGMA synchronous;")
        sync_mode = cursor.fetchone()[0]
        self.assertEqual(sync_mode, 1, f"Expected synchronous NORMAL (1), got {sync_mode}")
        db_conn.close()

    def test_record_insertion_and_ordering(self):
        """Verify add_record inserts properly and get_all_records returns in created_at DESC, id DESC order."""
        id1 = self.history_db.add_record(
            title="Track 1 - Naat Sharif",
            source_type="youtube",
            source_path="https://youtube.com/watch?v=naat1",
            duration_sec=180.5,
            output_path="/export/naat1.mp3",
            output_format="mp3",
            file_size_bytes=5242880
        )
        self.assertIsInstance(id1, int)
        self.assertGreater(id1, 0)

        id2 = self.history_db.add_record(
            title="Track 2 - Qawwali Mehfil",
            source_type="file",
            source_path="C:/music/qawwali.wav",
            duration_sec=360.0,
            output_path="/export/qawwali.mp4",
            output_format="mp4",
            file_size_bytes=20971520
        )
        self.assertGreater(id2, id1)

        records = self.history_db.get_all_records()
        self.assertEqual(len(records), 2)
        # Should be ordered newest first (id2, then id1)
        self.assertEqual(records[0]["id"], id2)
        self.assertEqual(records[0]["title"], "Track 2 - Qawwali Mehfil")
        self.assertEqual(records[0]["source_type"], "file")
        self.assertEqual(records[0]["output_format"], "mp4")
        self.assertEqual(records[0]["file_size_bytes"], 20971520)

        self.assertEqual(records[1]["id"], id1)
        self.assertEqual(records[1]["title"], "Track 1 - Naat Sharif")
        self.assertEqual(records[1]["source_type"], "youtube")
        self.assertEqual(records[1]["output_format"], "mp3")

    def test_get_record_by_id(self):
        """Verify get_record_by_id returns specific record or None."""
        rec_id = self.history_db.add_record(
            title="Single Track",
            source_type="file",
            source_path="track.wav",
            duration_sec=45.0,
            output_path="track.mp3",
            output_format="mp3",
            file_size_bytes=1024
        )
        rec = self.history_db.get_record_by_id(rec_id)
        self.assertIsNotNone(rec)
        self.assertEqual(rec["title"], "Single Track")
        self.assertEqual(rec["duration_sec"], 45.0)

        none_rec = self.history_db.get_record_by_id(99999)
        self.assertIsNone(none_rec)

    def test_delete_record(self):
        """Verify delete_record removes target record and returns boolean."""
        id1 = self.history_db.add_record("A", "file", "a", 10.0, "a", "mp3", 100)
        id2 = self.history_db.add_record("B", "file", "b", 20.0, "b", "mp3", 200)

        self.assertTrue(self.history_db.delete_record(id1))
        records = self.history_db.get_all_records()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["id"], id2)

        # Deleting already deleted record should return False
        self.assertFalse(self.history_db.delete_record(id1))

    def test_clear_all(self):
        """Verify clear_all wipes all records."""
        for i in range(5):
            self.history_db.add_record(f"Track {i}", "file", f"p{i}", 30.0, f"o{i}", "mp3", 500)
        self.assertEqual(len(self.history_db.get_all_records()), 5)

        self.assertTrue(self.history_db.clear_all())
        self.assertEqual(len(self.history_db.get_all_records()), 0)

    def test_unicode_and_special_characters(self):
        """Verify UTF-8, Arabic/Urdu, emojis and symbols are preserved without data corruption."""
        urdu_title = "نصرت فتح علی خان - قوالی: دم مست قلندر (Special Live [HQ]) 🎵"
        rec_id = self.history_db.add_record(
            title=urdu_title,
            source_type="youtube",
            source_path="https://youtube.com/watch?v=sample_urdu",
            duration_sec=512.4,
            output_path="C:/Exports/دم مست قلندر.mp3",
            output_format="mp3",
            file_size_bytes=15000000
        )
        rec = self.history_db.get_record_by_id(rec_id)
        self.assertIsNotNone(rec)
        self.assertEqual(rec["title"], urdu_title)
        self.assertEqual(rec["output_path"], "C:/Exports/دم مست قلندر.mp3")

    def test_concurrent_reads_and_writes(self):
        """Verify thread-safety: concurrent readers and writers never crash or deadlock."""
        num_writers = 4
        records_per_writer = 25
        num_readers = 4
        errors = []

        def writer_task(writer_id):
            try:
                for i in range(records_per_writer):
                    self.history_db.add_record(
                        title=f"Concurrent_{writer_id}_{i}",
                        source_type="file",
                        source_path=f"/path/{writer_id}/{i}",
                        duration_sec=float(i * 10),
                        output_path=f"/out/{writer_id}/{i}.mp3",
                        output_format="mp3",
                        file_size_bytes=i * 1000
                    )
            except Exception as e:
                errors.append(f"Writer error: {e}")

        def reader_task():
            try:
                for _ in range(20):
                    _ = self.history_db.get_all_records()
            except Exception as e:
                errors.append(f"Reader error: {e}")

        threads = []
        for w in range(num_writers):
            threads.append(threading.Thread(target=writer_task, args=(w,)))
        for _ in range(num_readers):
            threads.append(threading.Thread(target=reader_task))

        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10.0)

        self.assertEqual(len(errors), 0, f"Concurrent execution errors encountered: {errors}")
        all_records = self.history_db.get_all_records()
        self.assertEqual(len(all_records), num_writers * records_per_writer)


if __name__ == "__main__":
    unittest.main(verbosity=2)
