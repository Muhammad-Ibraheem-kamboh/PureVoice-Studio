# PureVoice Studio E2E Test Records

- **Date**: 2026-11-22
- **Hardware Profile**: Intel Core i7 (2-core / 4-thread), 8GB RAM, No GPU
- **Python**: 3.11 (Virtual Environment)
- **FFmpeg**: 9.1-full_build (WinGet)
- **Model**: UVR-MDX-NET-Voc_FT.onnx

## Summary

```
Ran 20 tests in 93.281s
OK (Total: 20 | Passed: 20 | Skipped: 0 | Failed: 0 | Errors: 0)
Exit Code: 0
```

## Detailed Results

| Test ID | Area | Result |
|---|---|---|
| `test_t1_1_hardware_thread_capping` | Capped to 2 CPU threads | PASS |
| `test_t1_2_process_priority_regulation` | `BELOW_NORMAL_PRIORITY_CLASS` (16384) | PASS |
| `test_t1_3_zero_cache_hygiene` | 0-byte idle temp folder | PASS |
| `test_t1_4_mp3_320k_export` | Genuine 320kbps MP3 encoding | PASS |
| `test_t1_5_lossless_mp4_video_remux` | `-c:v copy -c:a aac` video sync | PASS |
| `test_t1_6_history_db_crud_and_wal` | SQLite WAL mode & CRUD | PASS |
| `test_t1_7_sequential_fifo_queue_worker` | Sequential FIFO (1-by-1) | PASS |
| `test_t1_8_eta_calculation` | ~2.5x track length on 2-core CPU | PASS |
| `test_t1_9_desktop_gui_smoke` | CustomTkinter desktop interface | PASS |
| `test_t1_10_launcher_bat_script` | `run_desktop.bat` launcher verification | PASS |
| `test_t2_1_empty_and_whitespace_inputs` | Whitespace & empty filtering | PASS |
| `test_t2_2_zero_byte_corrupt_media` | Rejection of 0-byte/corrupt media | PASS |
| `test_t2_3_non_existent_file_paths` | Graceful missing file handling | PASS |
| `test_t2_4_concurrent_queue_additions` | Multi-threaded addition safety | PASS |
| `test_t2_5_rapid_pause_resume_cancel` | Rapid state control without deadlock | PASS |
| `test_t2_6_special_characters_in_titles` | Arabic/Urdu unicode title preservation | PASS |
| `test_t3_1_full_pipeline_integration` | End-to-end worker + DB + engine | PASS |
| `test_t3_2_auto_delete_source_behavior` | Auto-deletion on success | PASS |
| `test_t3_3_dual_format_interactions` | Audio MP3 vs Video MP4 output | PASS |
| `test_t4_1_islamic_content_creator_batch_scenario` | Qawwali, Naat, Ghazal batch runs | PASS |
