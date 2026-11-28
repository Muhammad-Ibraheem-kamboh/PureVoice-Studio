"""
test_queue_worker.py - Unit and Integration Tests for QueueWorker & QueueItem
PureVoice Studio - Native Desktop App
"""

import os
import sys
import time
import queue
import shutil
import tempfile
import threading
import unittest
from unittest.mock import patch, MagicMock
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import separator_engine
from core.history_db import HistoryDB
from core.queue_worker import (
    QueueWorker,
    QueueItem,
    calculate_eta,
    parse_batch_input,
)


class TestQueueWorker(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="pv_test_qw_")
        self.db_path = os.path.join(self.test_dir, "test_queue.db")
        self.history_db = HistoryDB(db_path=self.db_path)
        self.event_queue = queue.Queue()
        self.worker = QueueWorker(
            history_db=self.history_db,
            event_queue=self.event_queue,
            auto_start=False
        )
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        try:
            self.worker.stop()
        except Exception:
            pass
        if os.path.exists(self.test_dir):
            shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_multi_item_parsing(self):
        """Verify parse_batch_input and add_items handle newlines, spaces, URLs, and paths."""
        raw_text = """
           https://www.youtube.com/watch?v=video1   
        
        C:\\Users\\Music\\naat_sharif.wav
        
           https://youtu.be/video2
           
        """
        parsed = parse_batch_input(raw_text)
        self.assertEqual(len(parsed), 3)
        self.assertEqual(parsed[0], "https://www.youtube.com/watch?v=video1")
        self.assertEqual(parsed[1], "C:\\Users\\Music\\naat_sharif.wav")
        self.assertEqual(parsed[2], "https://youtu.be/video2")

        # Test add_items
        items = self.worker.add_items(
            sources=raw_text,
            output_format="mp3",
            export_dir=self.test_dir,
            auto_delete=False
        )
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0].source_type, "youtube")
        self.assertEqual(items[1].source_type, "file")
        self.assertEqual(items[2].source_type, "youtube")
        self.assertEqual(len(self.worker.queue), 3)

    def test_eta_calculation(self):
        """Verify ETA calculation follows duration * 2.5 formula for 2-core CPU."""
        self.assertEqual(calculate_eta(0.0), 0.0)
        self.assertEqual(calculate_eta(120.0), 300.0)
        self.assertEqual(calculate_eta(65.5), 163.8)

        # When media info returns duration, queue item eta_sec is calculated
        mock_info = {"title": "Sample Qawwali", "duration_sec": 200.0}
        with patch.object(separator_engine, "get_media_info", return_value=mock_info):
            items = self.worker.add_items("https://youtube.com/watch?v=dummy")
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].duration_sec, 200.0)
            self.assertEqual(items[0].eta_sec, 500.0)

    def test_fifo_processing_order(self):
        """Verify QueueWorker executes items sequentially in strict FIFO order."""
        processed_order = []

        def mock_process(source, output_format, export_dir, auto_delete_source, progress_callback=None, **kwargs):
            processed_order.append(source)
            if progress_callback:
                progress_callback("Processing complete")
            return {
                "status": "COMPLETED",
                "title": f"Title for {source}",
                "source": source,
                "output_path": os.path.join(export_dir, f"{source}.mp3"),
                "output_format": output_format,
                "file_size_bytes": 1000,
                "duration_sec": 10.0
            }

        with patch.object(separator_engine, "process_track", side_effect=mock_process), \
             patch.object(separator_engine, "purge_memory"), \
             patch.object(separator_engine, "purge_temp_dir"):

            sources = ["Track_Alpha", "Track_Beta", "Track_Gamma"]
            self.worker.add_items(sources=sources, output_format="mp3", export_dir=self.test_dir)
            self.assertEqual(len(self.worker.queue), 3)

            # Start queue
            self.worker.start_queue()

            # Wait for completion of all 3 items (timeout 5s)
            start_time = time.time()
            while time.time() - start_time < 5.0:
                with self.worker._lock:
                    if all(i.status == "COMPLETED" for i in self.worker.queue):
                        break
                time.sleep(0.05)

            self.assertEqual(processed_order, ["Track_Alpha", "Track_Beta", "Track_Gamma"])
            for item in self.worker.queue:
                self.assertEqual(item.status, "COMPLETED")
                self.assertEqual(item.progress, 100.0)

    def test_pause_and_resume_controls(self):
        """Verify pause_queue and start_queue correctly regulate processing state."""
        self.assertTrue(self.worker.is_paused)
        self.assertTrue(self.worker._paused)

        self.worker.start_queue()
        self.assertFalse(self.worker.is_paused)

        self.worker.pause_queue()
        self.assertTrue(self.worker.is_paused)

    def test_cancel_current_item(self):
        """Verify cancel_current terminates the active task, marks CANCELLED, and purges temp."""
        purge_temp_called = []

        def fake_purge_temp():
            purge_temp_called.append(True)
            return 0

        def blocking_process(source, output_format, export_dir, auto_delete_source, progress_callback=None, **kwargs):
            if progress_callback:
                progress_callback("Separating vocals with UVR-MDX-NET...")
            time.sleep(0.05)
            # Cancel while running
            self.worker.cancel_current()
            if progress_callback:
                progress_callback("Next step...")
            return {"status": "COMPLETED", "output_path": "cancelled.mp3"}

        with patch.object(separator_engine, "process_track", side_effect=blocking_process), \
             patch.object(separator_engine, "purge_temp_dir", side_effect=fake_purge_temp), \
             patch.object(separator_engine, "purge_memory"):

            items = self.worker.add_items(["Long_Running_Track"], output_format="mp3", export_dir=self.test_dir)
            self.worker.start_queue()

            # Wait for item to cancel
            start_time = time.time()
            while time.time() - start_time < 3.0:
                if items[0].status == "CANCELLED":
                    break
                time.sleep(0.05)

            self.assertEqual(items[0].status, "CANCELLED")
            self.assertTrue(len(purge_temp_called) > 0, "purge_temp_dir should be called upon cancellation")

    def test_clear_completed(self):
        """Verify clear_completed removes COMPLETED, FAILED, CANCELLED items while retaining PENDING."""
        items = self.worker.add_items(["Item_A", "Item_B", "Item_C", "Item_D"])
        self.assertEqual(len(self.worker.queue), 4)

        items[0].status = "COMPLETED"
        items[1].status = "FAILED"
        items[2].status = "CANCELLED"
        items[3].status = "PENDING"

        cleared_count = self.worker.clear_completed()
        self.assertEqual(cleared_count, 3)
        self.assertEqual(len(self.worker.queue), 1)
        self.assertEqual(self.worker.queue[0].source, "Item_D")

    def test_event_queue_emissions(self):
        """Verify events (ITEMS_ADDED, QUEUE_STARTED, ITEM_STARTED, ITEM_COMPLETED, QUEUE_IDLE) are emitted."""
        def mock_process(source, output_format, export_dir, auto_delete_source, progress_callback=None, **kwargs):
            if progress_callback:
                progress_callback("Separating vocals...")
            return {
                "status": "COMPLETED",
                "title": "Naat Track",
                "source": source,
                "output_path": os.path.join(export_dir, "naat.mp3"),
                "output_format": "mp3",
                "file_size_bytes": 4096,
                "duration_sec": 30.0
            }

        with patch.object(separator_engine, "process_track", side_effect=mock_process), \
             patch.object(separator_engine, "purge_memory"), \
             patch.object(separator_engine, "purge_temp_dir"):

            self.worker.add_items(["Single_Event_Track"], export_dir=self.test_dir)
            self.worker.start_queue()

            # Wait for completion
            start_time = time.time()
            while time.time() - start_time < 3.0:
                if self.worker.queue[0].status == "COMPLETED":
                    break
                time.sleep(0.05)

            events = []
            while not self.event_queue.empty():
                try:
                    events.append(self.event_queue.get_nowait()["event"])
                except queue.Empty:
                    break

            self.assertIn("ITEMS_ADDED", events)
            self.assertIn("QUEUE_STARTED", events)
            self.assertIn("ITEM_STARTED", events)
            self.assertIn("ITEM_PROGRESS", events)
            self.assertIn("ITEM_COMPLETED", events)
            self.assertIn("QUEUE_IDLE", events)

    def test_zero_cache_and_temp_purge_calls(self):
        """Verify separator_engine.purge_memory and purge_temp_dir are invoked after EVERY item."""
        purge_mem_mock = MagicMock()
        purge_temp_mock = MagicMock()

        def mock_process(source, output_format, export_dir, auto_delete_source, progress_callback=None, **kwargs):
            return {
                "status": "COMPLETED",
                "title": "Hygiene Test",
                "source": source,
                "output_path": os.path.join(export_dir, "hygiene.mp3"),
                "output_format": "mp3",
                "file_size_bytes": 1024,
                "duration_sec": 15.0
            }

        with patch.object(separator_engine, "process_track", side_effect=mock_process), \
             patch.object(separator_engine, "purge_memory", purge_mem_mock), \
             patch.object(separator_engine, "purge_temp_dir", purge_temp_mock):

            self.worker.add_items(["Track_1", "Track_2"], export_dir=self.test_dir)
            self.worker.start_queue()

            start_time = time.time()
            while time.time() - start_time < 3.0:
                if all(i.status == "COMPLETED" for i in self.worker.queue):
                    break
                time.sleep(0.05)

            # Must be called at least once per processed item (2 items -> >=2 calls)
            self.assertGreaterEqual(purge_mem_mock.call_count, 2)
            self.assertGreaterEqual(purge_temp_mock.call_count, 2)

    def test_error_handling_and_hygiene_on_failure(self):
        """Verify errors transition item to FAILED without crashing worker, and cleanup still occurs."""
        purge_mem_mock = MagicMock()
        purge_temp_mock = MagicMock()

        def failing_process(*args, **kwargs):
            raise RuntimeError("Fatal ONNX inference failure simulation")

        with patch.object(separator_engine, "process_track", side_effect=failing_process), \
             patch.object(separator_engine, "purge_memory", purge_mem_mock), \
             patch.object(separator_engine, "purge_temp_dir", purge_temp_mock):

            items = self.worker.add_items(["Corrupt_Track"], export_dir=self.test_dir)
            self.worker.start_queue()

            start_time = time.time()
            while time.time() - start_time < 3.0:
                if items[0].status == "FAILED":
                    break
                time.sleep(0.05)

            self.assertEqual(items[0].status, "FAILED")
            self.assertIn("Fatal ONNX inference failure simulation", items[0].error_msg)
            # Hygiene must be executed even on failure in finally block
            self.assertTrue(purge_mem_mock.called)
            self.assertTrue(purge_temp_mock.called)

    def test_history_db_logging_on_success(self):
        """Verify successful conversion is automatically committed to HistoryDB."""
        def mock_process(source, output_format, export_dir, auto_delete_source, progress_callback=None, **kwargs):
            out_file = os.path.join(export_dir, "Nusrat_Vocals.mp3")
            with open(out_file, "w") as f:
                f.write("mock audio")
            return {
                "status": "COMPLETED",
                "title": "Nusrat Fateh Ali Khan - Dum Mast Qalandar",
                "source": source,
                "output_path": out_file,
                "output_format": "mp3",
                "file_size_bytes": os.path.getsize(out_file),
                "duration_sec": 360.0
            }

        with patch.object(separator_engine, "process_track", side_effect=mock_process), \
             patch.object(separator_engine, "purge_memory"), \
             patch.object(separator_engine, "purge_temp_dir"):

            self.worker.add_items(["https://youtube.com/watch?v=dum_mast"], export_dir=self.test_dir)
            self.worker.start_queue()

            start_time = time.time()
            while time.time() - start_time < 3.0:
                if self.worker.queue[0].status == "COMPLETED":
                    break
                time.sleep(0.05)

            records = self.history_db.get_all_records()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["title"], "Nusrat Fateh Ali Khan - Dum Mast Qalandar")
            self.assertEqual(records[0]["output_format"], "mp3")
            self.assertEqual(records[0]["duration_sec"], 360.0)

    def test_concurrent_add_items(self):
        """Verify thread safety when adding items concurrently from multiple threads."""
        threads = []
        num_threads = 4
        items_per_thread = 10

        def add_batch(thread_id):
            items = [f"Concurrent_Track_{thread_id}_{i}" for i in range(items_per_thread)]
            self.worker.add_items(items, export_dir=self.test_dir)

        for i in range(num_threads):
            t = threading.Thread(target=add_batch, args=(i,))
            threads.append(t)
            t.start()

        for t in threads:
            t.join()

        self.assertEqual(len(self.worker.queue), num_threads * items_per_thread)


if __name__ == "__main__":
    unittest.main(verbosity=2)
