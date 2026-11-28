"""
queue_worker.py - Batch Queue Worker & Execution Lifecycle
PureVoice Studio Pro - Native Desktop App

Enforces:
1. Sequential FIFO processing (concurrency = 1) strictly honoring Intel 2-core / 8GB RAM constraints.
2. Thread-safe background execution with daemon worker thread.
3. Batch parsing supporting multi-URL strings (newline-separated) and local file selections.
4. Duplicate URL & file detection with alert emission and unique filtering.
5. Live metadata resolution and ETA calculation (~2.5x track duration on 2-core CPU).
6. Robust cancellation with immediate subprocess abort (no waiting on cancelled jobs).
7. Per-item controls: start_item_now, retry_item, remove_item, move_up, move_down.
8. Queue lifecycle controls: start_queue, pause_queue, cancel_current, clear_completed.
9. Asynchronous event emission via queue.Queue for non-blocking GUI reactions.
10. Smart music gap silence trimming integration.
11. Zero-cache and RAM hygiene: mandatory purge_memory() and purge_temp_dir() after EVERY queue item.
"""

import os
import re
import time
import uuid
import queue
import logging
import threading
from pathlib import Path
from dataclasses import dataclass, field, asdict
from typing import Optional, List, Dict, Any, Union, Callable

import separator_engine
from .history_db import HistoryDB

logger = logging.getLogger("QueueWorker")


@dataclass
class QueueItem:
    """Represents a single audio/video extraction task in the processing queue."""
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    source: str = ""
    source_type: str = "file"  # 'youtube' or 'file'
    output_format: str = "mp3"  # 'mp3' or 'mp4'
    export_dir: str = "outputs"
    auto_delete_source: bool = False
    trim_silence: bool = False
    organize_subfolders: bool = False
    title: str = "Unknown Track"
    duration_sec: float = 0.0
    eta_sec: float = 0.0
    status: str = "PENDING"  # PENDING, DOWNLOADING, PROCESSING, COMPLETED, FAILED, PAUSED, CANCELLED
    progress: float = 0.0
    error_msg: Optional[str] = None
    output_path: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """Returns a serializable dictionary representation of the queue item."""
        return asdict(self)


def calculate_eta(duration_sec: float) -> float:
    """
    Calculates estimated conversion time based on track length.
    Rule of thumb for 2-core CPU without GPU is ~2.5x audio duration.
    """
    dur = float(duration_sec or 0.0)
    return round(dur * 2.5, 1)


def normalize_source_key(source: str) -> str:
    """Returns canonical normalized key for deduplication across URLs and paths."""
    s = str(source).strip()
    yt_id = separator_engine.extract_youtube_id(s)
    if yt_id:
        return f"youtube:{yt_id.lower()}"
    try:
        p = Path(s)
        if p.exists():
            return f"file:{str(p.resolve()).lower()}"
    except Exception:
        pass
    return f"raw:{s.lower()}"


def parse_batch_input(sources: Union[str, List[str]]) -> List[str]:
    """
    Parses newline-separated strings or lists of strings,
    strips whitespace, ignores blank lines, and returns a clean list of sources.
    """
    if isinstance(sources, str):
        raw_lines = sources.splitlines()
    elif isinstance(sources, (list, tuple)):
        raw_lines = []
        for s in sources:
            if isinstance(s, str):
                raw_lines.extend(s.splitlines())
            else:
                raw_lines.append(str(s))
    else:
        raw_lines = [str(sources)]

    clean_sources: List[str] = []
    for line in raw_lines:
        s = line.strip()
        if s:
            clean_sources.append(s)
    return clean_sources


class QueueWorker:
    """
    Thread-safe Sequential FIFO Queue Worker for PureVoice Studio Pro.
    Orchestrates batch item addition, deduplication, background processing, cancellation,
    pause/resume controls, item reordering, history logging, and zero-cache hygiene.
    """

    def __init__(
        self,
        history_db: Optional[HistoryDB] = None,
        event_queue: Optional[queue.Queue] = None,
        auto_start: bool = False
    ) -> None:
        self.history_db = history_db if history_db is not None else HistoryDB()
        self.event_queue = event_queue
        self._queue: List[QueueItem] = []
        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._running = True
        self._is_paused = not auto_start
        self._current_item: Optional[QueueItem] = None
        self._cancel_requested = False

        self._thread = threading.Thread(
            target=self._run_loop,
            name="PureVoiceQueueWorkerThread",
            daemon=True
        )
        self._thread.start()

    @property
    def queue(self) -> List[QueueItem]:
        """Provides access to the queue list."""
        with self._lock:
            return self._queue

    @property
    def is_paused(self) -> bool:
        """Returns True if the queue is currently paused."""
        return self._is_paused

    @property
    def _paused(self) -> bool:
        """Alias for is_paused for backward compatibility."""
        return self._is_paused

    @property
    def current_item(self) -> Optional[QueueItem]:
        """Returns the currently active QueueItem or None."""
        with self._lock:
            return self._current_item

    @property
    def is_busy(self) -> bool:
        """Returns True if a queue item is actively being processed."""
        with self._lock:
            return self._current_item is not None

    def get_queue_items(self) -> List[QueueItem]:
        """Returns a thread-safe snapshot copy of all items in the queue."""
        with self._lock:
            return list(self._queue)

    def add_items(
        self,
        sources: Union[List[str], str],
        output_format: str = "mp3",
        export_dir: str = "outputs",
        auto_delete: bool = True,
        trim_silence: bool = False,
        auto_start: bool = False,
        organize_subfolders: bool = False
    ) -> List[QueueItem]:
        """
        Parses newline-separated strings or lists, checks for duplicates,
        resolves metadata, calculates ETA, adds unique items, and optionally auto-starts.
        """
        clean_sources = parse_batch_input(sources)
        new_items: List[QueueItem] = []
        duplicate_sources: List[str] = []

        with self._lock:
            # Active queue keys that cannot be duplicated (PENDING, DOWNLOADING, PROCESSING, COMPLETED)
            active_keys = {
                normalize_source_key(item.source): item
                for item in self._queue
                if item.status in ("PENDING", "DOWNLOADING", "PROCESSING", "COMPLETED")
            }

            # If user is re-adding a previously FAILED or CANCELLED item, remove the old failed card
            inactive_items_to_remove = []
            for item in self._queue:
                if item.status in ("FAILED", "CANCELLED"):
                    k = normalize_source_key(item.source)
                    for src in clean_sources:
                        if normalize_source_key(src) == k:
                            inactive_items_to_remove.append(item.id)

            if inactive_items_to_remove:
                self._queue = [i for i in self._queue if i.id not in inactive_items_to_remove]

            seen_in_batch = set()
            unique_sources = []
            for src in clean_sources:
                key = normalize_source_key(src)
                if key in active_keys or key in seen_in_batch:
                    duplicate_sources.append(src)
                else:
                    seen_in_batch.add(key)
                    unique_sources.append(src)

        if duplicate_sources:
            logger.info(f"Omitted {len(duplicate_sources)} duplicate source(s)")
            self._emit_event(
                "DUPLICATES_DETECTED",
                count=len(duplicate_sources),
                duplicates=duplicate_sources
            )

        for src in unique_sources:
            is_url = (
                src.startswith("http://")
                or src.startswith("https://")
                or "youtube.com" in src
                or "youtu.be" in src
            )
            source_type = "youtube" if is_url else "file"

            title = Path(src).stem if ("/" in src or "\\" in src) else src
            duration_sec = 0.0
            try:
                info = separator_engine.get_media_info(src)
                if info:
                    resolved_title = info.get("title")
                    if resolved_title:
                        title = resolved_title
                    duration_sec = float(info.get("duration_sec") or 0.0)
            except Exception as e:
                logger.debug(f"Metadata extraction fallback for {src}: {e}")

            eta_sec = calculate_eta(duration_sec)

            item = QueueItem(
                id=str(uuid.uuid4()),
                source=src,
                source_type=source_type,
                output_format=str(output_format).lower(),
                export_dir=export_dir,
                auto_delete_source=bool(auto_delete),
                trim_silence=bool(trim_silence),
                organize_subfolders=bool(organize_subfolders),
                title=title,
                duration_sec=duration_sec,
                eta_sec=eta_sec,
                status="PENDING",
                progress=0.0,
                error_msg=None,
                output_path=None
            )
            new_items.append(item)

        with self._lock:
            self._queue.extend(new_items)
            if auto_start and new_items:
                self._is_paused = False
            self._cv.notify_all()

        if new_items:
            self._emit_event("ITEMS_ADDED", items=[item.to_dict() for item in new_items])

        return new_items

    def start_queue(self) -> None:
        """Starts or resumes processing of pending items."""
        with self._lock:
            self._is_paused = False
            self._cv.notify_all()
        self._emit_event("QUEUE_STARTED")

    def pause_queue(self) -> None:
        """Pauses processing after the current item finishes."""
        with self._lock:
            self._is_paused = True
            self._cv.notify_all()
        self._emit_event("QUEUE_PAUSED")

    def cancel_item(self, item_id: str) -> bool:
        """
        Cancels a specific item by ID.
        If currently running, immediately terminates underlying subprocesses.
        """
        with self._lock:
            for item in self._queue:
                if item.id == item_id:
                    if self._current_item is not None and self._current_item.id == item_id:
                        self._cancel_requested = True
                        item.status = "CANCELLED"
                        item.error_msg = "Cancelled by user"
                        try:
                            separator_engine.abort_active_task()
                            separator_engine.purge_temp_dir()
                        except Exception:
                            pass
                        self._cv.notify_all()
                        self._emit_event("ITEM_CANCELLED", item=item)
                        return True
                    elif item.status in ("PENDING", "PAUSED"):
                        item.status = "CANCELLED"
                        item.error_msg = "Cancelled by user"
                        self._cv.notify_all()
                        self._emit_event("ITEM_CANCELLED", item=item)
                        return True
        return False

    def cancel_current(self) -> bool:
        """Cancels the currently running item, sets status to CANCELLED, and cleans temp files."""
        with self._lock:
            if self._current_item is not None:
                return self.cancel_item(self._current_item.id)
            return False

    def start_item_now(self, item_id: str, preempt_current: bool = True) -> bool:
        """
        Promotes an item to the front of pending items and unpauses the queue.
        If another item is currently processing and preempt_current is True,
        safely preempts the active item (re-queuing it as PENDING) and runs the requested item immediately.
        """
        with self._lock:
            target = None
            for idx, item in enumerate(self._queue):
                if item.id == item_id:
                    target = item
                    self._queue.pop(idx)
                    break
            if target:
                target.status = "PENDING"
                target.progress = 0.0
                target.error_msg = None

                if preempt_current and self._current_item is not None and self._current_item.id != item_id:
                    curr = self._current_item
                    self._cancel_requested = True
                    separator_engine.abort_active_task()
                    curr.status = "PENDING"
                    curr.progress = 0.0
                    curr.error_msg = None

                self._queue.insert(0, target)
                self._is_paused = False
                self._cv.notify_all()
                self._emit_event("ITEM_PRIORITIZED", item=target)
                return True
        return False

    def retry_item(self, item_id: str) -> bool:
        """Resets a CANCELLED or FAILED item back to PENDING."""
        with self._lock:
            for item in self._queue:
                if item.id == item_id:
                    item.status = "PENDING"
                    item.progress = 0.0
                    item.error_msg = None
                    self._is_paused = False
                    self._cv.notify_all()
                    self._emit_event("ITEM_RETRIED", item=item)
                    return True
        return False

    def remove_item(self, item_id: str) -> bool:
        """Removes an individual item completely from the queue."""
        with self._lock:
            if self._current_item is not None and self._current_item.id == item_id:
                self.cancel_item(item_id)
            before = len(self._queue)
            self._queue = [i for i in self._queue if i.id != item_id]
            if len(self._queue) < before:
                self._cv.notify_all()
                self._emit_event("ITEM_REMOVED", item_id=item_id)
                return True
        return False

    def move_up(self, item_id: str) -> bool:
        """Moves an item up by one position in the queue."""
        with self._lock:
            for idx, item in enumerate(self._queue):
                if item.id == item_id and idx > 0:
                    if idx == 1 and self._current_item is not None and self._queue[0].id == self._current_item.id:
                        return False
                    self._queue[idx], self._queue[idx - 1] = self._queue[idx - 1], self._queue[idx]
                    self._cv.notify_all()
                    self._emit_event("QUEUE_REORDERED")
                    return True
        return False

    def move_down(self, item_id: str) -> bool:
        """Moves an item down by one position in the queue."""
        with self._lock:
            for idx, item in enumerate(self._queue):
                if item.id == item_id and idx < len(self._queue) - 1:
                    if idx == 0 and self._current_item is not None and self._queue[0].id == self._current_item.id:
                        return False
                    self._queue[idx], self._queue[idx + 1] = self._queue[idx + 1], self._queue[idx]
                    self._cv.notify_all()
                    self._emit_event("QUEUE_REORDERED")
                    return True
        return False

    def clear_completed(self) -> int:
        """Removes all items with status COMPLETED, FAILED, CANCELLED from queue."""
        with self._lock:
            before_count = len(self._queue)
            self._queue = [
                item for item in self._queue
                if item.status not in ("COMPLETED", "FAILED", "CANCELLED")
            ]
            cleared_count = before_count - len(self._queue)
            self._cv.notify_all()
        self._emit_event("QUEUE_CLEARED", cleared_count=cleared_count)
        return cleared_count

    def stop(self) -> None:
        """Terminates the worker background thread cleanly."""
        self._running = False
        with self._cv:
            self._cv.notify_all()
        if self._thread.is_alive() and threading.current_thread() != self._thread:
            self._thread.join(timeout=2.0)

    def _has_pending(self) -> bool:
        return any(item.status == "PENDING" for item in self._queue)

    def _run_loop(self) -> None:
        """Background thread executing sequential FIFO item processing."""
        separator_engine.enforce_system_constraints()

        while self._running:
            item_to_process: Optional[QueueItem] = None

            with self._cv:
                while self._running and (self._is_paused or not self._has_pending()):
                    self._cv.wait(timeout=0.2)

                if not self._running:
                    break

                if self._is_paused:
                    continue

                for item in self._queue:
                    if item.status == "PENDING":
                        item_to_process = item
                        break

            if item_to_process is not None:
                self._process_item(item_to_process)

    def _process_item(self, item: QueueItem) -> None:
        with self._lock:
            if item.status != "PENDING" or self._is_paused:
                return
            self._current_item = item
            self._cancel_requested = False
            item.status = "DOWNLOADING" if item.source_type == "youtube" else "PROCESSING"
            item.progress = 5.0
            self._emit_event("ITEM_STARTED", item=item)

        def _progress_cb(msg: str):
            if self._cancel_requested:
                separator_engine.abort_active_task()
                raise InterruptedError("Processing cancelled by user")

            msg_str = str(msg)
            msg_lower = msg_str.lower()
            if "chunk" in msg_lower:
                item.status = "PROCESSING"
                m = re.search(r"\((\d+)%\)", msg_str)
                if m:
                    chunk_pct = float(m.group(1))
                    item.progress = min(85.0, max(30.0, 30.0 + (chunk_pct * 0.55)))
                else:
                    item.progress = max(item.progress, 35.0)
            elif "youtube" in msg_lower or "downloading" in msg_lower or "fetching" in msg_lower:
                item.status = "DOWNLOADING"
                item.progress = max(item.progress, 15.0)
            elif "extracting" in msg_lower:
                item.status = "PROCESSING"
                item.progress = max(item.progress, 30.0)
            elif "separating" in msg_lower or "model" in msg_lower:
                item.status = "PROCESSING"
                item.progress = max(item.progress, 30.0)
            elif "trimming" in msg_lower:
                item.status = "PROCESSING"
                item.progress = max(item.progress, 88.0)
            elif "encoding" in msg_lower or "remuxing" in msg_lower:
                item.status = "PROCESSING"
                item.progress = max(item.progress, 94.0)
            elif "finished" in msg_lower or "success" in msg_lower:
                item.progress = 100.0

            self._emit_event("ITEM_PROGRESS", item=item, message=msg_str)

        try:
            if self._cancel_requested:
                raise InterruptedError("Processing cancelled by user")

            target_export_dir = item.export_dir
            if getattr(item, "organize_subfolders", False):
                sub = "Vocals_Video" if str(item.output_format).lower() in ("video", "mp4") else "Vocals_Audio"
                target_export_dir = str(Path(item.export_dir) / sub)

            result = separator_engine.process_track(
                source=item.source,
                output_format=item.output_format,
                export_dir=target_export_dir,
                auto_delete_source=item.auto_delete_source,
                progress_callback=_progress_cb,
                trim_silence=item.trim_silence,
                cancel_check=lambda: self._cancel_requested
            )

            with self._lock:
                if self._cancel_requested:
                    item.status = "CANCELLED"
                    item.error_msg = "Cancelled by user"
                    self._emit_event("ITEM_CANCELLED", item=item)
                else:
                    item.status = "COMPLETED"
                    item.progress = 100.0
                    if not result or not isinstance(result, dict):
                        result = {}
                    item.output_path = result.get("output_path")
                    if result.get("title"):
                        item.title = result.get("title")
                    if result.get("duration_sec"):
                        item.duration_sec = float(result.get("duration_sec"))

                    # Log to history DB
                    if self.history_db is not None:
                        try:
                            self.history_db.add_record(
                                title=item.title,
                                source_type=item.source_type,
                                source_path=item.source,
                                duration_sec=item.duration_sec,
                                output_path=item.output_path or "",
                                output_format=result.get("output_format", item.output_format),
                                file_size_bytes=int(result.get("file_size_bytes", 0))
                            )
                        except Exception as db_err:
                            logger.error(f"Failed to record history for {item.title}: {db_err}")

                    self._emit_event("ITEM_COMPLETED", item=item, result=result)

        except InterruptedError:
            with self._lock:
                if item.status != "PENDING":
                    item.status = "CANCELLED"
                    item.error_msg = "Cancelled by user"
                self._emit_event("ITEM_CANCELLED", item=item)
        except Exception as e:
            with self._lock:
                if self._cancel_requested:
                    if item.status != "PENDING":
                        item.status = "CANCELLED"
                        item.error_msg = "Cancelled by user"
                    self._emit_event("ITEM_CANCELLED", item=item)
                else:
                    item.status = "FAILED"
                    item.error_msg = str(e)
                    self._emit_event("ITEM_FAILED", item=item, error=str(e))
        finally:
            # Mandatory RAM & Zero-Cache Hygiene after EVERY item
            try:
                separator_engine.purge_memory()
                separator_engine.purge_temp_dir()
            except Exception as hygiene_err:
                logger.warning(f"Error during post-item hygiene cleanup: {hygiene_err}")

            with self._lock:
                self._current_item = None
                self._cancel_requested = False
                has_pending = any(i.status == "PENDING" for i in self._queue)
                if not has_pending:
                    self._emit_event("QUEUE_IDLE")

    def _emit_event(self, event_name: str, item: Optional[QueueItem] = None, **kwargs) -> None:
        """Puts a structured event dictionary onto the event queue if configured."""
        if self.event_queue is not None:
            evt: Dict[str, Any] = {"event": event_name, **kwargs}
            if item is not None:
                evt["item"] = item.to_dict()
            try:
                self.event_queue.put(evt, block=False)
            except Exception as e:
                logger.debug(f"Event queue put exception: {e}")
