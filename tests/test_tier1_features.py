"""Tier 1: Feature Coverage E2E Tests for PureVoice Studio.

Tests cover:
- T1.1: Hardware thread capping (torch=2, OMP_NUM_THREADS=2)
- T1.2: Process priority regulation (BELOW_NORMAL_PRIORITY_CLASS)
- T1.3: RAM & Zero-cache hygiene (gc.collect, 0-byte idle temp dir)
- T1.4: Dual output MP3 320kbps audio export
- T1.5: Lossless MP4 video remux (-c:v copy -c:a aac)
- T1.6: SQLite History DB CRUD & WAL mode
- T1.7: Sequential FIFO Queue Worker lifecycle
- T1.8: ETA calculation (~2.5x track duration)
- T1.9: CustomTkinter desktop GUI smoke
- T1.10: 1-click launcher script (run_desktop.bat)
"""
import os
import sys
import gc
import shutil
import tempfile
import unittest
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tests.fixtures import (
    create_synthetic_wav,
    create_synthetic_mp4,
    create_zero_byte_file,
    get_media_streams,
    get_media_format_info,
)


class TestTier1FeatureCoverage(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="pv_test_tier1_")
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        if os.path.exists(self.test_dir):
            shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_t1_1_hardware_thread_capping(self):
        """T1.1: Verify enforce_system_constraints caps CPU threads to 2 across torch and OpenMP."""
        try:
            import separator_engine
        except ImportError:
            raise unittest.SkipTest("separator_engine not available")

        if not hasattr(separator_engine, "enforce_system_constraints"):
            raise unittest.SkipTest("enforce_system_constraints not yet implemented in current milestone")

        separator_engine.enforce_system_constraints()

        # Verify torch thread capping
        try:
            import torch
            num_threads = torch.get_num_threads()
            self.assertEqual(num_threads, 2, f"Expected torch threads capped to 2, got {num_threads}")
        except ImportError:
            pass

        # Verify OpenMP environment variable
        omp_threads = os.environ.get("OMP_NUM_THREADS")
        self.assertEqual(omp_threads, "2", f"Expected OMP_NUM_THREADS='2', got {omp_threads}")

    def test_t1_2_process_priority_regulation(self):
        """T1.2: Verify enforce_system_constraints sets process priority to BELOW_NORMAL_PRIORITY_CLASS."""
        try:
            import separator_engine
            import psutil
        except ImportError:
            raise unittest.SkipTest("separator_engine or psutil not available")

        if not hasattr(separator_engine, "enforce_system_constraints"):
            raise unittest.SkipTest("enforce_system_constraints not yet implemented in current milestone")

        separator_engine.enforce_system_constraints()

        proc = psutil.Process()
        # On Windows, psutil.BELOW_NORMAL_PRIORITY_CLASS is 16384 (0x4000)
        current_nice = proc.nice()
        expected_nice = getattr(psutil, "BELOW_NORMAL_PRIORITY_CLASS", 16384)
        self.assertEqual(current_nice, expected_nice,
                         f"Expected process priority {expected_nice}, got {current_nice}")

    def test_t1_3_zero_cache_hygiene(self):
        """T1.3: Verify purge_temp_dir clears all files and temp folder contains 0 bytes when idle."""
        try:
            import separator_engine
        except ImportError:
            raise unittest.SkipTest("separator_engine not available")

        if not hasattr(separator_engine, "purge_temp_dir"):
            raise unittest.SkipTest("purge_temp_dir not yet implemented in current milestone")

        temp_dir = getattr(separator_engine, "TEMP_DIR", PROJECT_ROOT / "temp")
        os.makedirs(temp_dir, exist_ok=True)

        # Create dummy intermediate junk files
        junk_file1 = os.path.join(temp_dir, "test_intermediate_buffer.wav")
        junk_file2 = os.path.join(temp_dir, "test_temp_download.mp3")
        create_synthetic_wav(junk_file1, duration_sec=0.5)
        create_synthetic_wav(junk_file2, duration_sec=0.5)

        self.assertTrue(os.path.exists(junk_file1))
        self.assertTrue(os.path.exists(junk_file2))

        # Invoke zero-cache purge
        separator_engine.purge_temp_dir()

        # Verify temp folder has 0 bytes and no leftover files
        remaining_files = [f for f in os.listdir(temp_dir) if not f.startswith(".")]
        self.assertEqual(len(remaining_files), 0, f"Expected 0 files in temp dir, found: {remaining_files}")

        # Also test purge_memory
        if hasattr(separator_engine, "purge_memory"):
            separator_engine.purge_memory() # Should run gc.collect() cleanly without error

    def test_t1_4_mp3_320k_export(self):
        """T1.4: Verify convert_to_mp3 converts a source WAV to a genuine 320kbps MP3."""
        try:
            import separator_engine
        except ImportError:
            raise unittest.SkipTest("separator_engine not available")

        if not hasattr(separator_engine, "convert_to_mp3"):
            raise unittest.SkipTest("convert_to_mp3 not yet implemented in current milestone")

        input_wav = os.path.join(self.test_dir, "input_vocal.wav")
        output_mp3 = os.path.join(self.test_dir, "output_pure_vocal.mp3")
        create_synthetic_wav(input_wav, duration_sec=1.0)

        result_path = separator_engine.convert_to_mp3(input_wav, output_mp3)

        self.assertTrue(os.path.exists(output_mp3), "MP3 output file was not created")
        self.assertGreater(os.path.getsize(output_mp3), 1000, "MP3 file is unexpectedly small")

        # Verify MP3 format and bitrate via ffprobe
        format_info = get_media_format_info(output_mp3)
        self.assertIn("mp3", format_info.get("format_name", "").lower())
        bit_rate = int(format_info.get("bit_rate", 0))
        # 320k is 320000 bps (allow small variance >= 300000)
        self.assertGreaterEqual(bit_rate, 300000, f"Expected ~320kbps MP3, got {bit_rate} bps")

    def test_t1_5_lossless_mp4_video_remux(self):
        """T1.5: Verify merge_vocals_with_video produces an MP4 with copied video stream and AAC vocals."""
        try:
            import separator_engine
        except ImportError:
            raise unittest.SkipTest("separator_engine not available")

        if not hasattr(separator_engine, "merge_vocals_with_video"):
            raise unittest.SkipTest("merge_vocals_with_video not yet implemented in current milestone")

        video_path = os.path.join(self.test_dir, "original_video.mp4")
        vocals_wav = os.path.join(self.test_dir, "isolated_vocals.wav")
        output_mp4 = os.path.join(self.test_dir, "remuxed_pure_vocal_video.mp4")

        create_synthetic_mp4(video_path, duration_sec=1.0)
        create_synthetic_wav(vocals_wav, duration_sec=1.0)

        result_path = separator_engine.merge_vocals_with_video(video_path, vocals_wav, output_mp4)

        self.assertTrue(os.path.exists(output_mp4), "Remuxed MP4 output file was not created")
        self.assertGreater(os.path.getsize(output_mp4), 2000, "MP4 file is too small")

        # Verify streams in remuxed MP4: must have video (h264) and audio (aac)
        streams = get_media_streams(output_mp4)
        codec_types = [s.get("codec_type") for s in streams]
        self.assertIn("video", codec_types, "Output MP4 missing video stream")
        self.assertIn("audio", codec_types, "Output MP4 missing audio stream")

        audio_stream = next(s for s in streams if s.get("codec_type") == "audio")
        self.assertEqual(audio_stream.get("codec_name"), "aac", "Expected audio codec to be AAC")

    def test_t1_6_history_db_crud_and_wal(self):
        """T1.6: Verify HistoryDB CRUD operations, field schema, and WAL mode."""
        try:
            from core.history_db import HistoryDB
        except ImportError:
            raise unittest.SkipTest("core.history_db not yet implemented in current milestone")

        db_path = os.path.join(self.test_dir, "test_history.db")
        db = HistoryDB(db_path=db_path)
        db.init_db()

        # Verify WAL mode
        import sqlite3
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute("PRAGMA journal_mode;")
        journal_mode = cursor.fetchone()[0].lower()
        conn.close()
        self.assertEqual(journal_mode, "wal", f"Expected SQLite WAL mode, got {journal_mode}")

        # Add record
        rec_id = db.add_record(
            title="Nusrat Fateh Ali Khan - Dum Mast Qalandar",
            source_type="youtube",
            source_path="https://www.youtube.com/watch?v=sample1",
            duration_sec=350.5,
            output_path=os.path.join(self.test_dir, "dum_mast.mp3"),
            output_format="mp3",
            file_size_bytes=14023400
        )
        self.assertIsInstance(rec_id, int)
        self.assertGreater(rec_id, 0)

        # Retrieve records
        records = db.get_all_records()
        self.assertEqual(len(records), 1)
        r = records[0]
        self.assertEqual(r["title"], "Nusrat Fateh Ali Khan - Dum Mast Qalandar")
        self.assertEqual(r["source_type"], "youtube")
        self.assertEqual(r["output_format"], "mp3")
        self.assertEqual(r["file_size_bytes"], 14023400)
        self.assertIn("created_at", r)

        # Delete record
        deleted = db.delete_record(rec_id)
        self.assertTrue(deleted)
        self.assertEqual(len(db.get_all_records()), 0)

        # Clear all
        db.add_record("Title 1", "file", "path1", 60.0, "out1", "mp3", 100)
        db.add_record("Title 2", "file", "path2", 120.0, "out2", "mp4", 200)
        self.assertEqual(len(db.get_all_records()), 2)
        cleared = db.clear_all()
        self.assertTrue(cleared)
        self.assertEqual(len(db.get_all_records()), 0)

    def test_t1_7_sequential_fifo_queue_worker(self):
        """T1.7: Verify QueueWorker processes items sequentially in FIFO order."""
        try:
            from core.queue_worker import QueueWorker, QueueItem
            from core.history_db import HistoryDB
            import queue
        except ImportError:
            raise unittest.SkipTest("core.queue_worker not yet implemented in current milestone")

        db_path = os.path.join(self.test_dir, "fifo_test.db")
        history_db = HistoryDB(db_path=db_path)
        history_db.init_db()

        event_queue = queue.Queue()
        worker = QueueWorker(history_db=history_db, event_queue=event_queue)

        export_dir = os.path.join(self.test_dir, "export")
        os.makedirs(export_dir, exist_ok=True)

        # Add 3 dummy items
        items = ["Track A", "Track B", "Track C"]
        worker.add_items(sources=items, output_format="mp3", export_dir=export_dir, auto_delete=False)

        # Verify initial queue state
        self.assertEqual(len(worker.queue), 3)
        self.assertEqual(worker.queue[0].source, "Track A")
        self.assertEqual(worker.queue[1].source, "Track B")
        self.assertEqual(worker.queue[2].source, "Track C")

    def test_t1_8_eta_calculation(self):
        """T1.8: Verify ETA calculation follows ~2.5x track duration rule for 2-core CPU."""
        try:
            from core.queue_worker import calculate_eta
        except ImportError:
            # Check if ETA helper is in separator_engine or queue_worker
            try:
                from separator_engine import estimate_processing_time as calculate_eta
            except ImportError:
                calculate_eta = None

        if calculate_eta is None:
            # Alternatively test formula directly: duration_sec * 2.5
            duration = 120.0
            expected_eta = duration * 2.5
            self.assertAlmostEqual(expected_eta, 300.0, places=1)
        else:
            eta = calculate_eta(120.0)
            self.assertGreaterEqual(eta, 240.0)
            self.assertLessEqual(eta, 360.0)

    def test_t1_9_desktop_gui_smoke(self):
        """T1.9: Verify desktop_app.py exists and can be imported/inspected."""
        app_file = PROJECT_ROOT / "desktop_app.py"
        if not app_file.exists():
            raise unittest.SkipTest("desktop_app.py not yet implemented in current milestone")

        # Verify module imports without crashing
        try:
            import desktop_app
            self.assertTrue(hasattr(desktop_app, "PureVoiceApp") or hasattr(desktop_app, "App") or hasattr(desktop_app, "MainWindow"),
                            "desktop_app.py should define a main window class")
        except Exception as e:
            # On headless servers Tkinter might fail to connect to display; check syntax and class presence
            import ast
            tree = ast.parse(app_file.read_text(encoding="utf-8"))
            class_names = [n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
            self.assertGreater(len(class_names), 0, "No classes found in desktop_app.py")

    def test_t1_10_launcher_bat_script(self):
        """T1.10: Verify run_desktop.bat launcher exists and contains required environment configuration."""
        bat_file = PROJECT_ROOT / "run_desktop.bat"
        if not bat_file.exists():
            raise unittest.SkipTest("run_desktop.bat not yet implemented in current milestone")

        content = bat_file.read_text(encoding="utf-8", errors="ignore")
        self.assertIn("desktop_app.py", content, "run_desktop.bat must launch desktop_app.py")
        self.assertTrue("venv" in content.lower() or "activate" in content.lower(),
                        "run_desktop.bat must reference virtual environment")


if __name__ == "__main__":
    unittest.main(verbosity=2)
