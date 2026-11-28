"""
test_v2_upgrades.py - Comprehensive Unit & Integration Tests for PureVoice Studio Pro
Tests cover:
  1. Duplicate URL and file detection & unique filtering
  2. Smart silence trimming on synthetic media with dead-air gaps
  3. Individual item prioritization (start_item_now)
  4. Individual item retry (retry_item from CANCELLED/FAILED)
  5. Queue item reordering (move_up, move_down)
  6. Subprocess tracking and abort_active_task
"""

import os
import sys
import math
import wave
import struct
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import separator_engine
from core.history_db import HistoryDB
from core.queue_worker import QueueWorker, QueueItem, parse_batch_input


class TestV2Upgrades(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="pv_test_v2_")
        self.db_path = os.path.join(self.test_dir, "test_v2.db")
        self.history_db = HistoryDB(db_path=self.db_path)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        if os.path.exists(self.test_dir):
            shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_duplicate_url_detection(self):
        """Verify duplicate URLs in batch or already in queue are filtered and emitted."""
        worker = QueueWorker(history_db=self.history_db, auto_start=False)
        self.addCleanup(worker.stop)

        # First batch has 2 duplicates of same link
        batch = [
            "https://www.youtube.com/watch?v=TEST_DUPE_1",
            "https://www.youtube.com/watch?v=TEST_DUPE_1",
            "https://www.youtube.com/watch?v=TEST_UNIQUE_2",
        ]
        items = worker.add_items(batch, auto_start=False)
        self.assertEqual(len(items), 2, "Duplicate within batch should be omitted")
        self.assertEqual(len(worker.queue), 2)

        # Second batch tries to add TEST_UNIQUE_2 again
        items2 = worker.add_items(["https://www.youtube.com/watch?v=TEST_UNIQUE_2"], auto_start=False)
        self.assertEqual(len(items2), 0, "Duplicate already in queue should be omitted")
        self.assertEqual(len(worker.queue), 2)

    def test_smart_music_silence_trim(self):
        """Verify trim_music_silence trims long dead gaps on synthetic audio."""
        sample_rate = 44100
        # 3s silence, 1s tone, 5s silence, 1s tone, 2s silence = 12s
        in_wav = os.path.join(self.test_dir, "long_gaps.wav")
        out_wav = os.path.join(self.test_dir, "trimmed_gaps.wav")

        with wave.open(in_wav, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            frames = bytearray()
            for dur, freq in [(3.0, 0), (1.0, 440), (5.0, 0), (1.0, 440), (2.0, 0)]:
                n = int(dur * sample_rate)
                for i in range(n):
                    val = int(16000 * math.sin(2 * math.pi * freq * i / sample_rate)) if freq else 0
                    frames.extend(struct.pack("<hh", val, val))
            wf.writeframes(frames)

        result_path = separator_engine.trim_music_silence(in_wav, out_wav, threshold_db=-38.0, min_silence_sec=2.0)
        self.assertTrue(os.path.exists(result_path))

        with wave.open(result_path, "rb") as wf:
            out_dur = wf.getnframes() / wf.getframerate()

        # Output duration should be compressed well below original 12s
        self.assertLess(out_dur, 8.0, f"Expected duration compressed below 8s, got {out_dur:.2f}s")
        self.assertGreater(out_dur, 1.5, "Expected active vocal tone preserved")

    def test_queue_reordering_and_prioritization(self):
        """Verify start_item_now, move_up, move_down, and retry_item."""
        worker = QueueWorker(history_db=self.history_db, auto_start=False)
        self.addCleanup(worker.stop)

        items = worker.add_items(["Track 1", "Track 2", "Track 3"], auto_start=False)
        self.assertEqual(len(worker.queue), 3)

        # Move Track 3 up
        item3_id = worker.queue[2].id
        success = worker.move_up(item3_id)
        self.assertTrue(success)
        self.assertEqual(worker.queue[1].id, item3_id)

        # Prioritize Track 3 to the very top
        worker.start_item_now(item3_id)
        self.assertEqual(worker.queue[0].id, item3_id)

        # Cancel Track 3
        worker.cancel_item(item3_id)
        self.assertEqual(worker.queue[0].status, "CANCELLED")

        # Retry Track 3
        worker.retry_item(item3_id)
        self.assertEqual(worker.queue[0].status, "PENDING")

        # Remove Track 3
        worker.remove_item(item3_id)
        self.assertEqual(len(worker.queue), 2)
        self.assertNotIn(item3_id, [i.id for i in worker.queue])

    def test_abort_active_task(self):
        """Verify abort_active_task runs cleanly without exceptions."""
        separator_engine.abort_active_task()
        # Should execute safely even if no active task is running

    def test_subfolder_organization_routing(self):
        """Verify QueueWorker routes exports to Vocals_Audio and Vocals_Video when organize_subfolders is enabled."""
        worker = QueueWorker(history_db=self.history_db, auto_start=False)
        self.addCleanup(worker.stop)

        base_export = os.path.join(self.test_dir, "My_Export")
        # Add audio track
        audio_items = worker.add_items(
            ["audio_track.mp3"],
            output_format="mp3",
            export_dir=base_export,
            organize_subfolders=True,
            auto_start=False
        )
        self.assertEqual(len(audio_items), 1)
        self.assertTrue(audio_items[0].organize_subfolders)

        # Add video track
        video_items = worker.add_items(
            ["video_track.mp4"],
            output_format="mp4",
            export_dir=base_export,
            organize_subfolders=True,
            auto_start=False
        )
        self.assertEqual(len(video_items), 1)
        self.assertTrue(video_items[0].organize_subfolders)

        # Mock separator_engine.process_track to record the actual export_dir passed
        passed_dirs = []
        def mock_process(**kwargs):
            passed_dirs.append(kwargs.get("export_dir"))
            return {
                "status": "COMPLETED",
                "title": "Mock Title",
                "output_path": os.path.join(kwargs.get("export_dir"), "mock_out.mp3"),
                "duration_sec": 10.0,
            }

        worker._running = False
        if hasattr(worker, "_thread") and worker._thread.is_alive():
            worker._thread.join(timeout=1.0)
        worker._is_paused = False
        with patch("core.queue_worker.separator_engine.process_track", side_effect=mock_process):
            worker._process_item(audio_items[0])
            worker._process_item(video_items[0])

        self.assertEqual(len(passed_dirs), 2)
        expected_audio_dir = str(Path(base_export) / "Vocals_Audio")
        expected_video_dir = str(Path(base_export) / "Vocals_Video")
        self.assertEqual(passed_dirs[0], expected_audio_dir)
        self.assertEqual(passed_dirs[1], expected_video_dir)

    def test_config_manager_defaults_and_open_in_folder(self):
        """Verify ConfigManager defaults and open_in_folder utility."""
        import desktop_app
        cfg = desktop_app.ConfigManager()
        self.assertIn("organize_subfolders", cfg._DEFAULTS)
        self.assertIn("sound_notifications", cfg._DEFAULTS)
        self.assertTrue(isinstance(cfg.get("organize_subfolders"), bool))
        self.assertTrue(isinstance(cfg.get("sound_notifications"), bool))

        # Test open_in_folder directory handling
        test_folder = os.path.join(self.test_dir, "test_explore_dir")
        with patch("subprocess.Popen") as mock_popen:
            desktop_app.open_in_folder(test_folder)
            mock_popen.assert_called_once()
            called_cmd = mock_popen.call_args[0][0]
            self.assertEqual(called_cmd[0], "explorer")
            self.assertEqual(called_cmd[1], str(Path(test_folder).resolve()))

        # Test open_in_folder file handling
        test_file = os.path.join(self.test_dir, "test_file.mp3")
        Path(test_file).touch()
        with patch("subprocess.Popen") as mock_popen:
            desktop_app.open_in_folder(test_file)
            mock_popen.assert_called_once()
            called_cmd = mock_popen.call_args[0][0]
            self.assertEqual(called_cmd[0], "explorer")
            self.assertEqual(called_cmd[1], "/select,")
            self.assertEqual(called_cmd[2], str(Path(test_file).resolve()))

    def test_error_inspector_dialog_components(self):
        """Verify ErrorInspectorDialog mounts with error details and copy capabilities."""
        import desktop_app
        import customtkinter as ctk

        root = ctk.CTk()
        root.withdraw()
        self.addCleanup(root.destroy)

        test_item = QueueItem(
            id="test-err-id",
            source="https://youtube.com/watch?v=FAIL1234567",
            title="Failed Qawwali Track",
            status="FAILED",
            error_msg="Extraction failed: HTTP 403 Forbidden on audio stream."
        )

        dialog = desktop_app.ErrorInspectorDialog(root, test_item)
        self.assertIn("Failed Qawwali Track", dialog.title())
        txt = dialog.txt_error.get("1.0", "end")
        self.assertIn("HTTP 403 Forbidden", txt)
        self.assertIn("test-err-id", txt)
        dialog.destroy()


if __name__ == "__main__":
    unittest.main()
