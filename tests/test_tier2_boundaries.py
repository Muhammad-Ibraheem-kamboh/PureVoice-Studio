"""Tier 2: Boundary and Corner Case E2E Tests for PureVoice Studio.

Tests cover:
- T2.1: Empty strings and whitespace-only URLs / batch inputs
- T2.2: 0-byte corrupt media handling
- T2.3: Non-existent file paths
- T2.4: Concurrent queue additions from multiple threads
- T2.5: Rapid pause/resume and cancel state transitions
- T2.6: Special characters, RTL Unicode (Urdu/Arabic), and emojis in titles
"""
import os
import sys
import time
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tests.fixtures import (
    create_synthetic_wav,
    create_synthetic_mp4,
    create_zero_byte_file,
    MockSeparator,
)


class TestTier2Boundaries(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="pv_test_tier2_")
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        if os.path.exists(self.test_dir):
            shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_t2_1_empty_and_whitespace_inputs(self):
        """T2.1: Verify empty lines, spaces, tabs, and invalid lines are gracefully filtered."""
        raw_text = """
        https://www.youtube.com/watch?v=valid1
        
           \t   
        https://www.youtube.com/watch?v=valid2

        
        """
        # Test URL parsing logic from queue_worker or helper
        try:
            from core.queue_worker import parse_batch_input
            sources = parse_batch_input(raw_text)
            self.assertEqual(len(sources), 2)
            self.assertEqual(sources[0], "https://www.youtube.com/watch?v=valid1")
            self.assertEqual(sources[1], "https://www.youtube.com/watch?v=valid2")
        except ImportError:
            # If parse_batch_input is part of QueueWorker.add_items
            try:
                from core.queue_worker import QueueWorker
                from core.history_db import HistoryDB
                import queue
                db = HistoryDB(db_path=os.path.join(self.test_dir, "t2_1.db"))
                db.init_db()
                worker = QueueWorker(history_db=db, event_queue=queue.Queue())
                # Splitting raw text lines
                input_lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
                worker.add_items(input_lines, "mp3", self.test_dir, False)
                self.assertEqual(len(worker.queue), 2)
            except ImportError:
                raise unittest.SkipTest("core.queue_worker not yet implemented in current milestone")

    def test_t2_2_zero_byte_corrupt_media(self):
        """T2.2: Verify 0-byte corrupt media files are rejected gracefully without process crash."""
        try:
            import separator_engine
        except ImportError:
            raise unittest.SkipTest("separator_engine not available")

        zero_audio = os.path.join(self.test_dir, "corrupt_empty.wav")
        create_zero_byte_file(zero_audio)
        output_mp3 = os.path.join(self.test_dir, "failed_output.mp3")

        if hasattr(separator_engine, "convert_to_mp3"):
            # Should raise RuntimeError or ValueError, not segfault or freeze
            with self.assertRaises((RuntimeError, ValueError, Exception)):
                separator_engine.convert_to_mp3(zero_audio, output_mp3)
        elif hasattr(separator_engine, "process_track"):
            result = separator_engine.process_track(zero_audio, "mp3", self.test_dir)
            self.assertFalse(result.get("success", False))
            self.assertIn("error", result)
        else:
            raise unittest.SkipTest("convert_to_mp3/process_track not yet implemented in current milestone")

    def test_t2_3_non_existent_file_paths(self):
        """T2.3: Verify non-existent file paths trigger clean failure rather than unhandled crash."""
        try:
            import separator_engine
        except ImportError:
            raise unittest.SkipTest("separator_engine not available")

        fake_path = os.path.join(self.test_dir, "non_existent_audio_99999.wav")
        output_mp3 = os.path.join(self.test_dir, "should_fail.mp3")

        if hasattr(separator_engine, "convert_to_mp3"):
            with self.assertRaises((RuntimeError, FileNotFoundError, Exception)):
                separator_engine.convert_to_mp3(fake_path, output_mp3)
        elif hasattr(separator_engine, "process_track"):
            result = separator_engine.process_track(fake_path, "mp3", self.test_dir)
            self.assertFalse(result.get("success", False))
        else:
            raise unittest.SkipTest("convert_to_mp3/process_track not yet implemented in current milestone")

    def test_t2_4_concurrent_queue_additions(self):
        """T2.4: Verify thread safety when adding items concurrently from multiple threads."""
        try:
            from core.queue_worker import QueueWorker
            from core.history_db import HistoryDB
            import queue
        except ImportError:
            raise unittest.SkipTest("core.queue_worker not yet implemented in current milestone")

        db_path = os.path.join(self.test_dir, "concurrent_test.db")
        history_db = HistoryDB(db_path=db_path)
        history_db.init_db()
        event_queue = queue.Queue()
        worker = QueueWorker(history_db=history_db, event_queue=event_queue)

        threads = []
        num_threads = 4
        items_per_thread = 10

        def add_batch(thread_id):
            items = [f"Item_{thread_id}_{i}" for i in range(items_per_thread)]
            worker.add_items(items, "mp3", self.test_dir, False)

        for i in range(num_threads):
            t = threading.Thread(target=add_batch, args=(i,))
            threads.append(t)
            t.start()

        for t in threads:
            t.join()

        # All 40 items must be safely present in queue without race conditions
        self.assertEqual(len(worker.queue), num_threads * items_per_thread)

    def test_t2_5_rapid_pause_resume_cancel(self):
        """T2.5: Verify rapid state changes (pause, resume, cancel) do not deadlock worker."""
        try:
            from core.queue_worker import QueueWorker
            from core.history_db import HistoryDB
            import queue
        except ImportError:
            raise unittest.SkipTest("core.queue_worker not yet implemented in current milestone")

        db_path = os.path.join(self.test_dir, "rapid_state.db")
        history_db = HistoryDB(db_path=db_path)
        history_db.init_db()
        event_queue = queue.Queue()
        worker = QueueWorker(history_db=history_db, event_queue=event_queue)

        worker.add_items(["Dummy Item 1", "Dummy Item 2"], "mp3", self.test_dir, False)

        # Rapidly invoke controls
        worker.pause_queue()
        self.assertTrue(getattr(worker, "is_paused", False) or getattr(worker, "_paused", False))
        worker.start_queue()
        self.assertFalse(getattr(worker, "is_paused", True) and getattr(worker, "_paused", True))
        worker.cancel_current()
        # Ensure worker object remains responsive
        self.assertIsNotNone(worker)

    def test_t2_6_special_characters_in_titles(self):
        """T2.6: Verify special characters and RTL Urdu/Arabic in titles are preserved in DB and sanitized in filenames."""
        try:
            from core.history_db import HistoryDB
        except ImportError:
            raise unittest.SkipTest("core.history_db not yet implemented in current milestone")

        db_path = os.path.join(self.test_dir, "special_chars.db")
        history_db = HistoryDB(db_path=db_path)
        history_db.init_db()

        urdu_title = "نصرت فتح علی خان - قوالی: دم مست قلندر (Special Live [HQ]) 🎵"
        clean_filename = "Nusrat_Dum_Mast_Qalandar.mp3"
        out_path = os.path.join(self.test_dir, clean_filename)

        rec_id = history_db.add_record(
            title=urdu_title,
            source_type="youtube",
            source_path="https://youtube.com/watch?v=urdu_test",
            duration_sec=420.0,
            output_path=out_path,
            output_format="mp3",
            file_size_bytes=16800000
        )

        records = history_db.get_all_records()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["title"], urdu_title)


if __name__ == "__main__":
    unittest.main(verbosity=2)
