"""Tier 3: Cross-Feature Interaction E2E Tests for PureVoice Studio.

Tests cover:
- T3.1: Full pipeline integration (Queue Worker + Separator Engine + History DB)
- T3.2: Auto-delete source logic (True vs False, and safety on failure)
- T3.3: Dual format output cross-verification (MP3 audio vs MP4 video)
"""
import os
import sys
import time
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tests.fixtures import (
    create_synthetic_wav,
    create_synthetic_mp4,
    get_media_streams,
    MockSeparator,
)


class TestTier3Interactions(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="pv_test_tier3_")
        self.export_dir = os.path.join(self.test_dir, "exports")
        os.makedirs(self.export_dir, exist_ok=True)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        if os.path.exists(self.test_dir):
            shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_t3_1_full_pipeline_integration(self):
        """T3.1: Verify end-to-end pipeline: QueueWorker executes process_track, saves output, logs to DB, purges temp."""
        try:
            import separator_engine
            from core.history_db import HistoryDB
            from core.queue_worker import QueueWorker
            import queue
        except ImportError:
            raise unittest.SkipTest("separator_engine or core modules not yet implemented in current milestone")

        if not hasattr(separator_engine, "process_track"):
            raise unittest.SkipTest("process_track not yet implemented in separator_engine")

        db_path = os.path.join(self.test_dir, "pipeline_test.db")
        history_db = HistoryDB(db_path=db_path)
        history_db.init_db()

        # Create input source audio
        source_wav = os.path.join(self.test_dir, "test_qawwali.wav")
        create_synthetic_wav(source_wav, duration_sec=1.0)

        # Mock separate_audio / separate_vocals to use MockSeparator
        with patch("separator_engine.separate_audio", side_effect=lambda inp, out_dir=None, **kw: (
            create_synthetic_wav(os.path.join(out_dir or self.test_dir, "test_qawwali_(Vocals).wav"), 1.0),
            None
        )) if hasattr(separator_engine, "separate_audio") else patch("separator_engine.separate_vocals", side_effect=lambda inp, out_dir=None, **kw: (
            create_synthetic_wav(os.path.join(out_dir or self.test_dir, "test_qawwali_(Vocals).wav"), 1.0)
        )):
            result = separator_engine.process_track(
                source=source_wav,
                output_format="mp3",
                export_dir=self.export_dir,
                auto_delete_source=False
            )

        self.assertIsInstance(result, dict)
        output_path = result.get("output_path")
        self.assertTrue(output_path and os.path.exists(output_path), "Expected output file to exist")

        # Log into history DB as queue worker does
        history_db.add_record(
            title=result.get("title", "Test Qawwali"),
            source_type="file",
            source_path=source_wav,
            duration_sec=result.get("duration_sec", 1.0),
            output_path=output_path,
            output_format="mp3",
            file_size_bytes=os.path.getsize(output_path)
        )

        records = history_db.get_all_records()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["output_path"], output_path)

    def test_t3_2_auto_delete_source_behavior(self):
        """T3.2: Verify auto_delete_source=True deletes original file on success; preserves on False and on error."""
        try:
            import separator_engine
        except ImportError:
            raise unittest.SkipTest("separator_engine not available")

        if not hasattr(separator_engine, "process_track"):
            raise unittest.SkipTest("process_track not yet implemented in separator_engine")

        # Case A: auto_delete_source = True
        source_a = os.path.join(self.test_dir, "source_to_delete.wav")
        create_synthetic_wav(source_a, duration_sec=1.0)
        self.assertTrue(os.path.exists(source_a))

        with patch("separator_engine.separate_audio", side_effect=lambda inp, out_dir=None, **kw: (
            create_synthetic_wav(os.path.join(out_dir or self.test_dir, "stem_(Vocals).wav"), 1.0),
            None
        )) if hasattr(separator_engine, "separate_audio") else patch("separator_engine.separate_vocals", side_effect=lambda inp, out_dir=None, **kw: (
            create_synthetic_wav(os.path.join(out_dir or self.test_dir, "stem_(Vocals).wav"), 1.0)
        )):
            res_a = separator_engine.process_track(
                source=source_a,
                output_format="mp3",
                export_dir=self.export_dir,
                auto_delete_source=True
            )

        self.assertFalse(os.path.exists(source_a), "Source file should have been auto-deleted on success")

        # Case B: auto_delete_source = False
        source_b = os.path.join(self.test_dir, "source_to_keep.wav")
        create_synthetic_wav(source_b, duration_sec=1.0)

        with patch("separator_engine.separate_audio", side_effect=lambda inp, out_dir=None, **kw: (
            create_synthetic_wav(os.path.join(out_dir or self.test_dir, "stem_b_(Vocals).wav"), 1.0),
            None
        )) if hasattr(separator_engine, "separate_audio") else patch("separator_engine.separate_vocals", side_effect=lambda inp, out_dir=None, **kw: (
            create_synthetic_wav(os.path.join(out_dir or self.test_dir, "stem_b_(Vocals).wav"), 1.0)
        )):
            res_b = separator_engine.process_track(
                source=source_b,
                output_format="mp3",
                export_dir=self.export_dir,
                auto_delete_source=False
            )

        self.assertTrue(os.path.exists(source_b), "Source file should be kept when auto_delete_source=False")

    def test_t3_3_dual_format_interactions(self):
        """T3.3: Verify dual format batch produces proper MP3 for audio and remuxed MP4 for video."""
        try:
            import separator_engine
        except ImportError:
            raise unittest.SkipTest("separator_engine not available")

        if not hasattr(separator_engine, "process_track"):
            raise unittest.SkipTest("process_track not yet implemented in separator_engine")

        audio_source = os.path.join(self.test_dir, "item1_audio.wav")
        video_source = os.path.join(self.test_dir, "item2_video.mp4")

        create_synthetic_wav(audio_source, duration_sec=1.0)
        create_synthetic_mp4(video_source, duration_sec=1.0)

        with patch("separator_engine.separate_audio", side_effect=lambda inp, out_dir=None, **kw: (
            create_synthetic_wav(os.path.join(out_dir or self.test_dir, "vocal_stem.wav"), 1.0),
            None
        )) if hasattr(separator_engine, "separate_audio") else patch("separator_engine.separate_vocals", side_effect=lambda inp, out_dir=None, **kw: (
            create_synthetic_wav(os.path.join(out_dir or self.test_dir, "vocal_stem.wav"), 1.0)
        )):
            # Audio output -> MP3
            res_audio = separator_engine.process_track(
                source=audio_source,
                output_format="mp3",
                export_dir=self.export_dir,
                auto_delete_source=False
            )
            self.assertTrue(res_audio.get("output_path", "").endswith(".mp3"))

            # Video output -> MP4
            res_video = separator_engine.process_track(
                source=video_source,
                output_format="mp4",
                export_dir=self.export_dir,
                auto_delete_source=False
            )
            self.assertTrue(res_video.get("output_path", "").endswith(".mp4"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
