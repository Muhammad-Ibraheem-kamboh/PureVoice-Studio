"""
desktop_app.py - PureVoice Studio Pro | Native Desktop Application
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Production-grade CustomTkinter desktop application for Islamic vocal isolation.
Designed for Intel Core i7 2-core / 8GB RAM — no GPU required.

Key Features:
  1. Queue  — Paste multiple YouTube URLs / add files, deduplication alert,
              live ETA, per-item controls (Start Now, Retry, Remove, Up, Down),
              Smart Music Gap Trimmer toggle, Auto-start toggle.
  2. History — Browse past conversions, 1-click play, reveal in Explorer, delete.
  3. Settings — Default export folder, format, auto-delete, silence trim, theme.
"""

# ── Thread-capping MUST happen before ANY torch/onnx import ──────────────────
import os
os.environ["OMP_NUM_THREADS"] = "2"
os.environ["OPENBLAS_NUM_THREADS"] = "2"
os.environ["MKL_NUM_THREADS"] = "2"
os.environ["NUMEXPR_NUM_THREADS"] = "2"

import sys
import io
import gc
import json
import queue
import shutil
import logging
import threading
import subprocess
import time
from pathlib import Path
from typing import Optional, Dict, Any, List, Tuple

# ── Ensure sys.stdout and sys.stderr are NEVER None under pythonw.exe ────────
_APP_LOG_PATH = Path(__file__).resolve().parent / "app.log"
class _SafeStream(io.TextIOBase):
    encoding = "utf-8"
    errors = "replace"
    mode = "w"
    name = "<safestream>"

    def __init__(self, log_path=None):
        self._log_path = log_path

    def write(self, s):
        if not s:
            return 0
        if self._log_path:
            try:
                with open(self._log_path, "a", encoding="utf-8", errors="replace") as f:
                    f.write(s)
            except Exception:
                pass
        return len(s)

    def flush(self): pass
    def isatty(self): return False
    def readable(self): return False
    def writable(self): return True
    def seekable(self): return False

if sys.stdout is None:
    sys.stdout = _SafeStream(_APP_LOG_PATH)
if sys.stderr is None:
    sys.stderr = _SafeStream(_APP_LOG_PATH)
if getattr(sys, "__stdout__", None) is None:
    sys.__stdout__ = sys.stdout
if getattr(sys, "__stderr__", None) is None:
    sys.__stderr__ = sys.stderr
if sys.stdin is None:
    sys.stdin = io.StringIO("")
if getattr(sys, "__stdin__", None) is None:
    sys.__stdin__ = sys.stdin

# ── Global Silent Subprocess Wrapper (Suppresses Flashing Windows Consoles) ──
if sys.platform == "win32":
    _orig_popen_init = subprocess.Popen.__init__

    def _silent_popen_init(self, *args, **kwargs):
        cmd = args[0] if args else kwargs.get("args")
        is_explorer = False
        if cmd:
            first_arg = cmd[0] if isinstance(cmd, (list, tuple)) else str(cmd).split()[0]
            if "explorer" in os.path.basename(str(first_arg)).lower():
                is_explorer = True
        if not is_explorer:
            startupinfo = kwargs.get("startupinfo")
            if startupinfo is None:
                startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 0  # SW_HIDE
            kwargs["startupinfo"] = startupinfo
            flags = kwargs.get("creationflags", 0)
            kwargs["creationflags"] = flags | 0x08000000  # CREATE_NO_WINDOW
        _orig_popen_init(self, *args, **kwargs)

    subprocess.Popen.__init__ = _silent_popen_init

# ── CustomTkinter & Tkinter ──────────────────────────────────────────────────
import customtkinter as ctk
from tkinter import filedialog, messagebox
import tkinter as tk

# ── Audio completion alerts ───────────────────────────────────────────────────
try:
    import winsound
    WINSOUND_AVAILABLE = True
except ImportError:
    WINSOUND_AVAILABLE = False

# ── PIL for thumbnail & icon display ──────────────────────────────────────────
try:
    from PIL import Image, ImageTk, ImageDraw, ImageFilter
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

# ── Project imports ───────────────────────────────────────────────────────────
_PROJECT_ROOT = Path(__file__).parent.resolve()
sys.path.insert(0, str(_PROJECT_ROOT))

import separator_engine
from core.history_db import HistoryDB
from core.queue_worker import QueueWorker, QueueItem

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S"
)
logger = logging.getLogger("PureVoiceDesktop")

# ── Constants ─────────────────────────────────────────────────────────────────
APP_NAME = "PureVoice Studio Pro"
APP_SUBTITLE = "Local AI Vocal Isolation • Smart Music Trimmer"
APP_VERSION = "2.5.0"
CONFIG_FILE = _PROJECT_ROOT / "config.json"
DB_PATH = _PROJECT_ROOT / "history.db"
DEFAULT_EXPORT_DIR = _PROJECT_ROOT / "outputs"
ASSETS_DIR = _PROJECT_ROOT / "assets"
ICON_ICO = ASSETS_DIR / "purevoice_studio_icon.ico" if (ASSETS_DIR / "purevoice_studio_icon.ico").exists() else (ASSETS_DIR / "icon.ico")
ICON_PNG = ASSETS_DIR / "purevoice_studio_icon_2048.png" if (ASSETS_DIR / "purevoice_studio_icon_2048.png").exists() else (ASSETS_DIR / "icon.png")
ICON_PNG_256 = ASSETS_DIR / "purevoice_studio_icon_256.png" if (ASSETS_DIR / "purevoice_studio_icon_256.png").exists() else ICON_PNG
LOGO_BANNER = ASSETS_DIR / "purevoice_studio_logo_fullhd_1920x1080.png"

DARK_BG = "#0B0E14"
CARD_BG = "#151922"
CARD_BG_HOVER = "#1C2230"
ACCENT = "#00C896"
ACCENT_HOVER = "#00A87A"
ACCENT_CYAN = "#00F5D4"
ACCENT_GOLD = "#FFD166"
ACCENT_RED = "#FF4D6A"
ACCENT_YELLOW = "#FFB347"
TEXT_PRIMARY = "#EAEBF4"
TEXT_SECONDARY = "#888EA8"
BORDER_COLOR = "#222738"

STATUS_COLORS = {
    "PENDING": TEXT_SECONDARY,
    "DOWNLOADING": "#4FC3F7",
    "PROCESSING": ACCENT_YELLOW,
    "COMPLETED": ACCENT,
    "FAILED": ACCENT_RED,
    "PAUSED": ACCENT_YELLOW,
    "CANCELLED": "#7A7F96",
}

STATUS_ICONS = {
    "PENDING": "⏳",
    "DOWNLOADING": "⬇️",
    "PROCESSING": "⚙️",
    "COMPLETED": "✅",
    "FAILED": "❌",
    "PAUSED": "⏸️",
    "CANCELLED": "🚫",
}


# ═══════════════════════════════════════════════════════════════════════════════
#  Config Manager
# ═══════════════════════════════════════════════════════════════════════════════
class ConfigManager:
    _DEFAULTS = {
        "export_dir": str(DEFAULT_EXPORT_DIR),
        "output_format": "mp3",
        "auto_delete_source": True,
        "trim_silence": True,
        "auto_start": True,
        "appearance_mode": "dark",
        "window_geometry": "1120x760",
        "organize_subfolders": False,
        "sound_notifications": True,
    }

    def __init__(self):
        self._data: Dict[str, Any] = dict(self._DEFAULTS)
        self._load()

    def _load(self):
        try:
            if CONFIG_FILE.exists():
                raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                self._data.update(raw)
        except Exception as e:
            logger.warning(f"Config load error: {e}")

    def save(self):
        try:
            CONFIG_FILE.write_text(
                json.dumps(self._data, indent=2, ensure_ascii=False),
                encoding="utf-8"
            )
        except Exception as e:
            logger.warning(f"Config save error: {e}")

    def get(self, key: str, default=None):
        return self._data.get(key, default if default is not None else self._DEFAULTS.get(key))

    def set(self, key: str, value):
        self._data[key] = value
        self.save()


# ═══════════════════════════════════════════════════════════════════════════════
#  Utility Helpers
# ═══════════════════════════════════════════════════════════════════════════════
def fmt_duration(secs: float) -> str:
    if not secs or secs <= 0:
        return "—"
    secs = int(secs)
    h, r = divmod(secs, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_size(size_bytes: int) -> str:
    if not size_bytes or size_bytes <= 0:
        return "—"
    for unit in ("B", "KB", "MB", "GB"):
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} TB"


def open_in_folder(path: str):
    try:
        p = Path(path).resolve()
        if p.is_file():
            subprocess.Popen(["explorer", "/select,", str(p)])
        else:
            p.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(["explorer", str(p)])
    except Exception as e:
        logger.error(f"open_in_folder error: {e}")


def play_file(path: str):
    try:
        os.startfile(path)
    except Exception as e:
        logger.error(f"play_file error: {e}")


# ═══════════════════════════════════════════════════════════════════════════════
#  ErrorInspectorDialog — 1-Click Error Diagnostic Modal
# ═══════════════════════════════════════════════════════════════════════════════
class ErrorInspectorDialog(ctk.CTkToplevel):
    def __init__(self, master, item: QueueItem):
        super().__init__(master)
        self.item = item
        self.title(f"Error Inspector • {item.title[:32] if item.title else 'Diagnostic'}")
        self.geometry("660x480")
        self.minsize(520, 360)
        self.configure(fg_color=DARK_BG)

        # Center relative to master
        self.update_idletasks()
        try:
            x = master.winfo_rootx() + max(0, (master.winfo_width() - 660) // 2)
            y = master.winfo_rooty() + max(0, (master.winfo_height() - 480) // 2)
            self.geometry(f"+{x}+{y}")
        except Exception:
            pass

        try:
            top = master.winfo_toplevel() if hasattr(master, "winfo_toplevel") else master
            self.transient(top)
        except Exception:
            pass
        self.grab_set()

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # Header card
        header_card = ctk.CTkFrame(self, fg_color=CARD_BG, corner_radius=10)
        header_card.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))
        header_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            header_card, text="❌", font=ctk.CTkFont(size=26)
        ).grid(row=0, column=0, rowspan=2, padx=14, pady=10)

        ctk.CTkLabel(
            header_card, text="Extraction / Conversion Failed",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=ACCENT_RED, anchor="w"
        ).grid(row=0, column=1, sticky="w", pady=(8, 2))

        title_txt = item.title if item.title else item.source
        ctk.CTkLabel(
            header_card, text=f"Track: {title_txt[:75]}",
            font=ctk.CTkFont(size=11), text_color=TEXT_SECONDARY, anchor="w"
        ).grid(row=1, column=1, sticky="w", pady=(0, 8))

        # Section Label
        ctk.CTkLabel(
            self, text="Diagnostic Error Log & Traceback:",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=TEXT_PRIMARY, anchor="w"
        ).grid(row=1, column=0, sticky="w", padx=18, pady=(4, 4))

        # Scrollable Textbox with exact error details
        self.txt_error = ctk.CTkTextbox(
            self,
            font=ctk.CTkFont(family="Consolas", size=11),
            fg_color="#0E1118",
            border_color=BORDER_COLOR,
            border_width=1,
            text_color="#FFA4A4",
            corner_radius=8,
            wrap="word"
        )
        self.txt_error.grid(row=2, column=0, sticky="nsew", padx=16, pady=4)

        err_text = item.error_msg if item.error_msg else "No specific error traceback was captured."
        content = (
            f"Task ID: {item.id}\n"
            f"Source: {item.source}\n"
            f"Output Format: {item.output_format.upper()}\n"
            f"Status: {item.status}\n"
            f"--------------------------------------------------------------------------------\n"
            f"{err_text}\n"
        )
        self.txt_error.insert("1.0", content)
        self.txt_error.configure(state="disabled")

        # Bottom Button Bar
        btn_bar = ctk.CTkFrame(self, fg_color="transparent")
        btn_bar.grid(row=3, column=0, sticky="ew", padx=16, pady=(10, 16))

        self.btn_copy = ctk.CTkButton(
            btn_bar, text="📋 Copy Diagnostic Log", width=175, height=32,
            fg_color="#253545", hover_color="#304458",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._copy_error
        )
        self.btn_copy.pack(side="left")

        btn_close = ctk.CTkButton(
            btn_bar, text="✕ Close", width=85, height=32,
            fg_color=BORDER_COLOR, hover_color="#2E3148",
            font=ctk.CTkFont(size=12),
            command=self.destroy
        )
        btn_close.pack(side="right")

    def _copy_error(self):
        try:
            self.clipboard_clear()
            raw = f"PureVoice Studio Error Report\nTrack: {self.item.title}\nSource: {self.item.source}\nError:\n{self.item.error_msg}"
            self.clipboard_append(raw)
            self.btn_copy.configure(text="✓ Copied to Clipboard!", fg_color="#1B4D3E")
            self.after(2000, lambda: self.btn_copy.configure(text="📋 Copy Diagnostic Log", fg_color="#253545"))
        except Exception as e:
            logger.error(f"Clipboard copy error: {e}")


# ═══════════════════════════════════════════════════════════════════════════════
#  QueueRowWidget — Interactive Item Card with Full Controls
# ═══════════════════════════════════════════════════════════════════════════════
class QueueRowWidget(ctk.CTkFrame):
    def __init__(
        self,
        master,
        item: QueueItem,
        on_cancel_cb,
        on_start_now_cb,
        on_retry_cb,
        on_remove_cb,
        on_move_up_cb,
        on_move_down_cb,
        **kwargs
    ):
        super().__init__(master, fg_color=CARD_BG, corner_radius=10, **kwargs)
        self.item = item
        self.on_cancel_cb = on_cancel_cb
        self.on_start_now_cb = on_start_now_cb
        self.on_retry_cb = on_retry_cb
        self.on_remove_cb = on_remove_cb
        self.on_move_up_cb = on_move_up_cb
        self.on_move_down_cb = on_move_down_cb
        self._action_buttons: List[ctk.CTkButton] = []
        self._build()

    def _build(self):
        self.grid_columnconfigure(1, weight=1)

        # Icon label
        icon = STATUS_ICONS.get(self.item.status, "⏳")
        self.lbl_icon = ctk.CTkLabel(self, text=icon, font=ctk.CTkFont(size=20), width=36)
        self.lbl_icon.grid(row=0, column=0, rowspan=2, padx=(10, 4), pady=8, sticky="ns")

        # Title
        title = self.item.title[:64] + "…" if len(self.item.title) > 64 else self.item.title
        self.lbl_title = ctk.CTkLabel(
            self, text=title,
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=TEXT_PRIMARY, anchor="w"
        )
        self.lbl_title.grid(row=0, column=1, sticky="w", padx=4, pady=(8, 0))

        # Status + Meta row
        self.lbl_meta = ctk.CTkLabel(
            self, text="",
            font=ctk.CTkFont(size=11),
            anchor="w"
        )
        self.lbl_meta.grid(row=1, column=1, sticky="w", padx=4, pady=(0, 2))

        # Progress bar
        self.progress_bar = ctk.CTkProgressBar(
            self, height=6, corner_radius=3,
            fg_color=BORDER_COLOR, progress_color=ACCENT
        )
        self.progress_bar.grid(row=2, column=1, sticky="ew", padx=(4, 10), pady=(0, 8))

        # Action buttons container frame
        self.btn_container = ctk.CTkFrame(self, fg_color="transparent")
        self.btn_container.grid(row=0, column=2, rowspan=3, padx=(4, 10), pady=8, sticky="e")

        self.refresh(self.item)

    def refresh(self, item: QueueItem):
        """Update all displayed fields and buttons to reflect latest item state."""
        self.item = item
        icon = STATUS_ICONS.get(item.status, "⏳")
        self.lbl_icon.configure(text=icon)

        title = item.title[:64] + "…" if len(item.title) > 64 else item.title
        self.lbl_title.configure(text=title)

        dur_str = fmt_duration(item.duration_sec)
        eta_str = fmt_duration(item.eta_sec)
        fmt_str = item.output_format.upper()
        trim_str = " • ✂️ Trim Gaps" if item.trim_silence else ""
        status_color = STATUS_COLORS.get(item.status, TEXT_SECONDARY)
        err_hint = f" ({item.error_msg[:30]}…)" if item.error_msg and item.status == "FAILED" else ""
        meta_txt = f"{item.status}{err_hint}  •  {fmt_str}{trim_str}  •  Duration: {dur_str}  •  ETA: {eta_str}"
        self.lbl_meta.configure(text=meta_txt, text_color=status_color)

        self.progress_bar.set(item.progress / 100.0)

        # Refresh action buttons based on item status
        for w in self.btn_container.winfo_children():
            w.destroy()

        # ── Buttons per status ───────────────────────────────────────────────
        if item.status in ("DOWNLOADING", "PROCESSING"):
            # Running track: Allow immediate cancel
            btn_cancel = ctk.CTkButton(
                self.btn_container, text="✕ Cancel", width=72, height=28,
                fg_color=ACCENT_RED, hover_color="#CC3A55",
                font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda: self.on_cancel_cb(self.item.id)
            )
            btn_cancel.pack(side="left", padx=2)

        elif item.status == "PENDING":
            # Pending track: Allow Start Now, Up, Down, Cancel, Remove
            btn_start_now = ctk.CTkButton(
                self.btn_container, text="▶ Start Now", width=82, height=28,
                fg_color="#1B4D3E", hover_color="#246050",
                font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda: self.on_start_now_cb(self.item.id)
            )
            btn_start_now.pack(side="left", padx=2)

            btn_up = ctk.CTkButton(
                self.btn_container, text="▲", width=26, height=28,
                fg_color=BORDER_COLOR, hover_color="#2E3348",
                font=ctk.CTkFont(size=10),
                command=lambda: self.on_move_up_cb(self.item.id)
            )
            btn_up.pack(side="left", padx=1)

            btn_down = ctk.CTkButton(
                self.btn_container, text="▼", width=26, height=28,
                fg_color=BORDER_COLOR, hover_color="#2E3348",
                font=ctk.CTkFont(size=10),
                command=lambda: self.on_move_down_cb(self.item.id)
            )
            btn_down.pack(side="left", padx=1)

            btn_remove = ctk.CTkButton(
                self.btn_container, text="✕", width=26, height=28,
                fg_color="#3A1A1A", hover_color="#4A2222",
                font=ctk.CTkFont(size=11),
                command=lambda: self.on_remove_cb(self.item.id)
            )
            btn_remove.pack(side="left", padx=2)

        elif item.status in ("CANCELLED", "FAILED"):
            # If FAILED, provide 1-click View Error diagnostic modal
            if item.status == "FAILED" and item.error_msg:
                btn_err = ctk.CTkButton(
                    self.btn_container, text="⚠️ View Error", width=92, height=28,
                    fg_color="#4A1A1A", hover_color="#6B2626",
                    text_color="#FFA4A4",
                    font=ctk.CTkFont(size=11, weight="bold"),
                    command=lambda: ErrorInspectorDialog(self.winfo_toplevel(), self.item)
                )
                btn_err.pack(side="left", padx=2)

            # Cancelled or Failed: Allow Retry, Start Now, Remove
            btn_retry = ctk.CTkButton(
                self.btn_container, text="🔄 Retry", width=68, height=28,
                fg_color="#253545", hover_color="#304458",
                font=ctk.CTkFont(size=11),
                command=lambda: self.on_retry_cb(self.item.id)
            )
            btn_retry.pack(side="left", padx=2)

            btn_start_now = ctk.CTkButton(
                self.btn_container, text="▶ Run", width=54, height=28,
                fg_color="#1B4D3E", hover_color="#246050",
                font=ctk.CTkFont(size=11),
                command=lambda: self.on_start_now_cb(self.item.id)
            )
            btn_start_now.pack(side="left", padx=2)

            btn_remove = ctk.CTkButton(
                self.btn_container, text="✕", width=26, height=28,
                fg_color="#3A1A1A", hover_color="#4A2222",
                font=ctk.CTkFont(size=11),
                command=lambda: self.on_remove_cb(self.item.id)
            )
            btn_remove.pack(side="left", padx=2)

        elif item.status == "COMPLETED" and item.output_path:
            # Completed: Play, Reveal in folder, Remove
            btn_play = ctk.CTkButton(
                self.btn_container, text="▶ Play", width=62, height=28,
                fg_color="#1B4D3E", hover_color="#246050",
                font=ctk.CTkFont(size=11),
                command=lambda: play_file(self.item.output_path)
            )
            btn_play.pack(side="left", padx=2)

            btn_folder = ctk.CTkButton(
                self.btn_container, text="📂", width=30, height=28,
                fg_color=BORDER_COLOR, hover_color="#2E3348",
                font=ctk.CTkFont(size=11),
                command=lambda: open_in_folder(self.item.output_path)
            )
            btn_folder.pack(side="left", padx=2)

            btn_remove = ctk.CTkButton(
                self.btn_container, text="✕", width=26, height=28,
                fg_color="#3A1A1A", hover_color="#4A2222",
                font=ctk.CTkFont(size=11),
                command=lambda: self.on_remove_cb(self.item.id)
            )
            btn_remove.pack(side="left", padx=2)


# ═══════════════════════════════════════════════════════════════════════════════
#  QueueTab
# ═══════════════════════════════════════════════════════════════════════════════
class QueueTab(ctk.CTkFrame):
    def __init__(self, master, worker: QueueWorker, config: ConfigManager, event_q: queue.Queue, **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self.worker = worker
        self.config = config
        self.event_q = event_q
        self._row_widgets: Dict[str, QueueRowWidget] = {}
        self._batch_mode_visible = False
        self._last_detected_url = ""
        self._preview_debounce_timer = None
        self._build()
        self._poll_events()

    @property
    def chk_trim(self):
        """Backward compatibility wrapper for trim silence check."""
        class _TrimWrapper:
            def __init__(self, cfg):
                self.cfg = cfg
            def get(self):
                return self.cfg.get("trim_silence", True)
        return _TrimWrapper(self.config)

    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        # ── Duplicate alert banner (hidden by default) ───────────────────────
        self.banner_alert = ctk.CTkFrame(self, fg_color="#382512", corner_radius=8, height=36)
        self.lbl_banner = ctk.CTkLabel(
            self.banner_alert,
            text="",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=ACCENT_YELLOW
        )
        self.lbl_banner.pack(side="left", padx=14, pady=6)
        ctk.CTkButton(
            self.banner_alert, text="Dismiss", width=64, height=24,
            fg_color="#4A3018", hover_color="#5C3C20",
            font=ctk.CTkFont(size=11),
            command=self._dismiss_banner
        ).pack(side="right", padx=10, pady=6)

        # ── Main Input Card ───────────────────────────────────────────────────
        input_card = ctk.CTkFrame(self, fg_color=CARD_BG, corner_radius=12)
        input_card.grid(row=1, column=0, sticky="ew", padx=16, pady=(10, 6))
        input_card.grid_columnconfigure(0, weight=1)

        # Card Title
        ctk.CTkLabel(
            input_card, text="🎬  YouTube & Media Downloader • Vocal Extractor",
            font=ctk.CTkFont(size=13, weight="bold"), text_color=ACCENT, anchor="w"
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(10, 2))

        # Subtitle
        ctk.CTkLabel(
            input_card,
            text="Paste your video/audio link below. Choose 'Start Now' to isolate vocals immediately, or 'Add to Queue' for batching.",
            font=ctk.CTkFont(size=11), text_color=TEXT_SECONDARY, anchor="w"
        ).grid(row=1, column=0, sticky="w", padx=14, pady=(0, 6))

        # ── 1. SaveFrom-style Hero URL Input Bar ──────────────────────────────
        bar_container = ctk.CTkFrame(
            input_card,
            fg_color="#0E1118",
            corner_radius=8,
            border_width=2,
            border_color="#10B981"
        )
        bar_container.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 6))
        bar_container.grid_columnconfigure(1, weight=1)

        # Platform Icon Badge
        self.lbl_bar_icon = ctk.CTkLabel(
            bar_container, text="🔗", font=ctk.CTkFont(size=14),
            width=32, text_color=TEXT_SECONDARY
        )
        self.lbl_bar_icon.grid(row=0, column=0, padx=(8, 2), pady=4)

        # URL Entry
        self.entry_url = ctk.CTkEntry(
            bar_container, height=38,
            font=ctk.CTkFont(size=12),
            placeholder_text="Paste your video link here...",
            fg_color="transparent", border_width=0,
            text_color=TEXT_PRIMARY
        )
        self.entry_url.grid(row=0, column=1, sticky="ew", padx=4, pady=4)
        self.entry_url.bind("<KeyRelease>", self._on_url_key_release)
        self.entry_url.bind("<Return>", lambda e: self._on_start_now_click())

        # Buttons frame inside hero bar
        btn_bar_frame = ctk.CTkFrame(bar_container, fg_color="transparent")
        btn_bar_frame.grid(row=0, column=2, padx=(0, 4), pady=4)

        self.btn_paste = ctk.CTkButton(
            btn_bar_frame, text="📋 Paste", width=70, height=32,
            fg_color="#1F2937", hover_color="#374151",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._paste_clipboard
        )
        self.btn_paste.pack(side="left", padx=2)

        self.btn_start_now = ctk.CTkButton(
            btn_bar_frame, text="⚡ Start Now", width=100, height=32,
            fg_color="#10B981", hover_color="#059669", text_color="#FFFFFF",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._on_start_now_click
        )
        self.btn_start_now.pack(side="left", padx=2)

        self.btn_add_queue = ctk.CTkButton(
            btn_bar_frame, text="➕ Add to Queue", width=116, height=32,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#FFFFFF",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._on_add_queue_click
        )
        self.btn_add_queue.pack(side="left", padx=2)

        # ── 2. SaveFrom-style Quick Preset & Option Pills ─────────────────────
        pills_frame = ctk.CTkFrame(input_card, fg_color="transparent")
        pills_frame.grid(row=3, column=0, sticky="ew", padx=14, pady=(0, 6))

        is_mp3 = self.config.get("output_format", "mp3") == "mp3"
        self.pill_mp3 = ctk.CTkButton(
            pills_frame, text="🎵 YouTube Mp3", height=28, corner_radius=14,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#10B981" if is_mp3 else BORDER_COLOR,
            hover_color="#059669" if is_mp3 else "#2E3148",
            text_color="#FFFFFF" if is_mp3 else TEXT_SECONDARY,
            command=self._select_mp3_preset
        )
        self.pill_mp3.pack(side="left", padx=(0, 6))

        self.pill_mp4 = ctk.CTkButton(
            pills_frame, text="🎬 YouTube Mp4", height=28, corner_radius=14,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#8B5CF6" if not is_mp3 else BORDER_COLOR,
            hover_color="#7C3AED" if not is_mp3 else "#2E3148",
            text_color="#FFFFFF" if not is_mp3 else TEXT_SECONDARY,
            command=self._select_mp4_preset
        )
        self.pill_mp4.pack(side="left", padx=(0, 6))

        self.pill_shorts = ctk.CTkButton(
            pills_frame, text="⚡ YouTube Shorts", height=28, corner_radius=14,
            font=ctk.CTkFont(size=11),
            fg_color=BORDER_COLOR, hover_color="#2E3148",
            text_color=TEXT_SECONDARY,
            command=self._select_shorts_preset
        )
        self.pill_shorts.pack(side="left", padx=(0, 6))

        trim_on = self.config.get("trim_silence", True)
        self.pill_trim = ctk.CTkButton(
            pills_frame,
            text="✂️ Smart Trim: ON" if trim_on else "✂️ Smart Trim: OFF",
            height=28, corner_radius=14,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#1E3A8A" if trim_on else BORDER_COLOR,
            hover_color="#2563EB" if trim_on else "#2E3148",
            text_color="#60A5FA" if trim_on else TEXT_SECONDARY,
            command=self._toggle_trim
        )
        self.pill_trim.pack(side="left", padx=(0, 6))

        self.pill_file = ctk.CTkButton(
            pills_frame, text="📂 Local File", height=28, corner_radius=14,
            font=ctk.CTkFont(size=11),
            fg_color=BORDER_COLOR, hover_color="#2E3148",
            text_color=TEXT_PRIMARY,
            command=self._add_files
        )
        self.pill_file.pack(side="left", padx=(0, 6))

        self.pill_batch = ctk.CTkButton(
            pills_frame, text="📝 Batch URLs", height=28, corner_radius=14,
            font=ctk.CTkFont(size=11),
            fg_color=BORDER_COLOR, hover_color="#2E3148",
            text_color=TEXT_PRIMARY,
            command=self._toggle_batch_box
        )
        self.pill_batch.pack(side="left", padx=(0, 0))

        # ── 3. Live Metadata & Platform Card (Hidden when empty) ─────────────
        self.card_preview = ctk.CTkFrame(
            input_card, fg_color="#0E121B", corner_radius=8,
            border_width=1, border_color="#1E2638"
        )
        self.card_preview.grid_columnconfigure(1, weight=1)

        self.lbl_badge_platform = ctk.CTkLabel(
            self.card_preview, text="🔴 YOUTUBE",
            font=ctk.CTkFont(size=10, weight="bold"),
            fg_color="#EF4444", text_color="#FFFFFF",
            corner_radius=4, width=84, height=24
        )
        self.lbl_badge_platform.grid(row=0, column=0, rowspan=2, padx=10, pady=8)

        self.lbl_preview_title = ctk.CTkLabel(
            self.card_preview, text="",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=TEXT_PRIMARY, anchor="w", wraplength=500
        )
        self.lbl_preview_title.grid(row=0, column=1, sticky="w", padx=4, pady=(6, 0))

        self.lbl_preview_meta = ctk.CTkLabel(
            self.card_preview, text="", font=ctk.CTkFont(size=11),
            text_color=TEXT_SECONDARY, anchor="w"
        )
        self.lbl_preview_meta.grid(row=1, column=1, sticky="w", padx=4, pady=(0, 6))

        prev_actions = ctk.CTkFrame(self.card_preview, fg_color="transparent")
        prev_actions.grid(row=0, column=2, rowspan=2, padx=10, pady=6)

        ctk.CTkButton(
            prev_actions, text="⚡ Start Now", width=92, height=28,
            fg_color="#10B981", hover_color="#059669", text_color="#FFFFFF",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_start_now_click
        ).pack(side="left", padx=2)

        ctk.CTkButton(
            prev_actions, text="➕ Queue", width=74, height=28,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#FFFFFF",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_add_queue_click
        ).pack(side="left", padx=2)

        # ── 4. Collapsible Batch Box (Hidden by default) ─────────────────────
        self.frame_batch = ctk.CTkFrame(input_card, fg_color="transparent")
        self.txt_batch = ctk.CTkTextbox(
            self.frame_batch, height=70,
            font=ctk.CTkFont(family="Consolas", size=11),
            fg_color="#0E1118", border_color=BORDER_COLOR, border_width=1,
            text_color=TEXT_PRIMARY, corner_radius=8
        )
        self.txt_batch.pack(fill="x", padx=14, pady=(0, 4))

        batch_btn_row = ctk.CTkFrame(self.frame_batch, fg_color="transparent")
        batch_btn_row.pack(fill="x", padx=14, pady=(0, 6))

        ctk.CTkButton(
            batch_btn_row, text="➕ Add All to Queue", width=130, height=28,
            fg_color=ACCENT, hover_color=ACCENT_HOVER,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_batch_add_queue
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            batch_btn_row, text="⚡ Start All Now", width=120, height=28,
            fg_color="#10B981", hover_color="#059669",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_batch_start_now
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            batch_btn_row, text="Close Batch", width=80, height=28,
            fg_color=BORDER_COLOR, hover_color="#2E3148",
            font=ctk.CTkFont(size=11),
            command=self._toggle_batch_box
        ).pack(side="left")

        # ── 5. Secondary Options & Queue Controls ───────────────────────────
        opts_frame = ctk.CTkFrame(input_card, fg_color="transparent")
        opts_frame.grid(row=5, column=0, sticky="ew", padx=14, pady=(2, 8))
        opts_frame.grid_columnconfigure(4, weight=1)

        ctk.CTkLabel(opts_frame, text="Save to:", font=ctk.CTkFont(size=11),
                     text_color=TEXT_SECONDARY).grid(row=0, column=0, sticky="w", padx=(0, 4))

        self.lbl_export_dir = ctk.CTkLabel(
            opts_frame,
            text=self._truncate_path(self.config.get("export_dir")),
            font=ctk.CTkFont(size=11), text_color=ACCENT, cursor="hand2"
        )
        self.lbl_export_dir.grid(row=0, column=1, sticky="w", padx=(0, 4))
        self.lbl_export_dir.bind("<Button-1>", lambda e: open_in_folder(self.config.get("export_dir")))

        ctk.CTkButton(
            opts_frame, text="📂 Open", width=58, height=24,
            fg_color=BORDER_COLOR, hover_color="#2E3148",
            font=ctk.CTkFont(size=11),
            command=lambda: open_in_folder(self.config.get("export_dir"))
        ).grid(row=0, column=2, sticky="w", padx=(0, 4))

        ctk.CTkButton(
            opts_frame, text="Change", width=56, height=24,
            fg_color=BORDER_COLOR, hover_color="#2E3148",
            font=ctk.CTkFont(size=11),
            command=self._pick_export_dir
        ).grid(row=0, column=3, sticky="w", padx=(0, 14))

        self.chk_autostart = ctk.CTkCheckBox(
            opts_frame,
            text="⚡ Auto-Start on Add",
            font=ctk.CTkFont(size=11),
            text_color=TEXT_PRIMARY,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, border_color=BORDER_COLOR,
            command=self._on_autostart_change
        )
        if self.config.get("auto_start", True):
            self.chk_autostart.select()
        self.chk_autostart.grid(row=0, column=5, sticky="e", padx=(0, 14))

        self.btn_start = ctk.CTkButton(
            opts_frame, text="▶ Start Queue", width=96, height=28,
            fg_color="#1B4D3E", hover_color="#246050",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._start_queue
        )
        self.btn_start.grid(row=0, column=6, padx=(0, 4))

        self.btn_pause = ctk.CTkButton(
            opts_frame, text="⏸ Pause", width=76, height=28,
            fg_color=BORDER_COLOR, hover_color="#2E3148",
            font=ctk.CTkFont(size=11),
            command=self._pause_queue
        )
        self.btn_pause.grid(row=0, column=7, padx=(0, 4))

        self.btn_clear = ctk.CTkButton(
            opts_frame, text="🗑 Clear Done", width=88, height=28,
            fg_color="#3A1A1A", hover_color="#4A2222",
            font=ctk.CTkFont(size=11),
            command=self._clear_completed
        )
        self.btn_clear.grid(row=0, column=8)

        # ── Status bar ────────────────────────────────────────────────────────
        status_frame = ctk.CTkFrame(self, fg_color=CARD_BG, corner_radius=10, height=34)
        status_frame.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 6))
        status_frame.grid_propagate(False)
        status_frame.grid_columnconfigure(1, weight=1)

        self.lbl_queue_status = ctk.CTkLabel(
            status_frame, text="🟢  Queue ready — paste links to isolate vocals",
            font=ctk.CTkFont(size=12), text_color=ACCENT, anchor="w"
        )
        self.lbl_queue_status.grid(row=0, column=0, sticky="w", padx=14, pady=5)

        self.lbl_queue_count = ctk.CTkLabel(
            status_frame, text="0 items",
            font=ctk.CTkFont(size=11), text_color=TEXT_SECONDARY, anchor="e"
        )
        self.lbl_queue_count.grid(row=0, column=1, sticky="e", padx=14, pady=5)

        # ── Queue scroll list ─────────────────────────────────────────────────
        self.scroll_frame = ctk.CTkScrollableFrame(
            self, fg_color="transparent",
            scrollbar_button_color=BORDER_COLOR,
            scrollbar_button_hover_color=ACCENT
        )
        self.scroll_frame.grid(row=3, column=0, sticky="nsew", padx=16, pady=(0, 10))
        self.scroll_frame.grid_columnconfigure(0, weight=1)

        self._empty_label = ctk.CTkLabel(
            self.scroll_frame,
            text="No items in queue.\nPaste video/audio link above and click 'Start Now' or 'Add to Queue' →",
            font=ctk.CTkFont(size=13), text_color=TEXT_SECONDARY
        )
        self._empty_label.grid(row=0, column=0, pady=40)

    # ── Preset & Pill Helpers ─────────────────────────────────────────────────
    def _fmt_selected(self) -> str:
        return self.config.get("output_format", "mp3")

    def _select_mp3_preset(self):
        self.config.set("output_format", "mp3")
        self.pill_mp3.configure(fg_color="#10B981", hover_color="#059669", text_color="#FFFFFF")
        self.pill_mp4.configure(fg_color=BORDER_COLOR, hover_color="#2E3148", text_color=TEXT_SECONDARY)

    def _select_mp4_preset(self):
        self.config.set("output_format", "mp4")
        self.pill_mp4.configure(fg_color="#8B5CF6", hover_color="#7C3AED", text_color="#FFFFFF")
        self.pill_mp3.configure(fg_color=BORDER_COLOR, hover_color="#2E3148", text_color=TEXT_SECONDARY)

    def _select_shorts_preset(self):
        cur_text = self.entry_url.get().strip()
        if not cur_text:
            self.entry_url.focus()
        self._select_mp4_preset()

    def _toggle_trim(self):
        trim_on = not self.config.get("trim_silence", True)
        self.config.set("trim_silence", trim_on)
        if trim_on:
            self.pill_trim.configure(
                text="✂️ Smart Trim: ON",
                fg_color="#1E3A8A", hover_color="#2563EB", text_color="#60A5FA"
            )
        else:
            self.pill_trim.configure(
                text="✂️ Smart Trim: OFF",
                fg_color=BORDER_COLOR, hover_color="#2E3148", text_color=TEXT_SECONDARY
            )

    def _toggle_batch_box(self):
        self._batch_mode_visible = not self._batch_mode_visible
        if self._batch_mode_visible:
            self.frame_batch.grid(row=6, column=0, sticky="ew", padx=14, pady=(0, 6))
            self.pill_batch.configure(fg_color="#1E3A8A", text_color="#60A5FA", text="📝 Batch URLs: OPEN")
        else:
            self.frame_batch.grid_remove()
            self.pill_batch.configure(fg_color=BORDER_COLOR, text_color=TEXT_PRIMARY, text="📝 Batch URLs")

    def _on_autostart_change(self):
        self.config.set("auto_start", bool(self.chk_autostart.get()))

    def _pick_export_dir(self):
        d = filedialog.askdirectory(
            title="Choose Export Folder",
            initialdir=self.config.get("export_dir")
        )
        if d:
            self.config.set("export_dir", d)
            self.lbl_export_dir.configure(text=self._truncate_path(d))

    def _truncate_path(self, path: str, max_len: int = 36) -> str:
        if len(path) <= max_len:
            return path
        return "…" + path[-(max_len - 1):]

    def _dismiss_banner(self):
        self.banner_alert.grid_remove()

    def _show_duplicate_alert(self, count: int):
        self.lbl_banner.configure(
            text=f"⚠️ Notice: {count} duplicate link(s) detected and omitted (already in queue or duplicated in text)."
        )
        self.banner_alert.grid(row=0, column=0, sticky="ew", padx=16, pady=(8, 0))

    # ── Platform Detection & Live Metadata ────────────────────────────────────
    def _detect_platform(self, url: str) -> Tuple[str, str, str]:
        """Returns (badge_text, badge_color, icon)."""
        u = url.lower()
        if "shorts" in u:
            return "⚡ SHORTS", "#F97316", "⚡"
        if "youtube.com" in u or "youtu.be" in u:
            return "🔴 YOUTUBE", "#EF4444", "🔴"
        if "tiktok.com" in u:
            return "🎵 TIKTOK", "#06B6D4", "🎵"
        if "instagram.com" in u:
            return "📸 INSTAGRAM", "#EC4899", "📸"
        if "soundcloud.com" in u:
            return "☁️ SOUNDCLOUD", "#F59E0B", "☁️"
        if u.startswith("http://") or u.startswith("https://"):
            return "🌐 WEB MEDIA", "#3B82F6", "🌐"
        return "🎵 MEDIA", "#6B7280", "🔗"

    def _on_url_key_release(self, event=None):
        url = self.entry_url.get().strip()
        if not url:
            self.lbl_bar_icon.configure(text="🔗", text_color=TEXT_SECONDARY)
            self.card_preview.grid_remove()
            return

        badge_text, badge_color, icon = self._detect_platform(url)
        self.lbl_bar_icon.configure(text=icon, text_color=badge_color)

        if url != self._last_detected_url and (url.startswith("http://") or url.startswith("https://") or "youtu" in url):
            self._last_detected_url = url
            if self._preview_debounce_timer:
                self.after_cancel(self._preview_debounce_timer)
            self._preview_debounce_timer = self.after(400, lambda: self._fetch_preview_for_url(url))

    def _fetch_preview_for_url(self, url: str):
        if not url:
            return
        badge_text, badge_color, icon = self._detect_platform(url)
        self.lbl_badge_platform.configure(text=badge_text, fg_color=badge_color, text_color="#FFFFFF")
        self.lbl_preview_title.configure(text="🔍 Fetching track details…", text_color=TEXT_SECONDARY)
        self.lbl_preview_meta.configure(text="")
        self.card_preview.grid(row=4, column=0, sticky="ew", padx=14, pady=(0, 6))

        def _bg():
            try:
                info = separator_engine.get_media_info(url)
                if info:
                    title = info.get("title", "Unknown Track")[:75]
                    dur = fmt_duration(float(info.get("duration_sec") or 0))
                    eta = fmt_duration(float(info.get("duration_sec") or 0) * 2.5)
                    meta_str = f"Duration: {dur}   •   Est. Separation: ~{eta}   •   Studio MDX-NET"

                    def _update_ui():
                        self.lbl_preview_title.configure(text=title, text_color=TEXT_PRIMARY)
                        self.lbl_preview_meta.configure(text=meta_str, text_color=TEXT_SECONDARY)
                    self.after(0, _update_ui)
                else:
                    self.after(0, lambda: self.lbl_preview_title.configure(text=url[:60], text_color=TEXT_PRIMARY))
            except Exception:
                self.after(0, lambda: self.lbl_preview_title.configure(text=url[:60], text_color=TEXT_PRIMARY))

        threading.Thread(target=_bg, daemon=True).start()

    def _paste_clipboard(self):
        try:
            text = self.clipboard_get().strip()
            if text:
                self.entry_url.delete(0, "end")
                self.entry_url.insert(0, text)
                self._on_url_key_release()
        except Exception:
            messagebox.showinfo("Clipboard", "Could not read clipboard or clipboard is empty.")

    # ── Queue Operations ──────────────────────────────────────────────────────
    def _on_start_now_click(self):
        url = self.entry_url.get().strip()
        if not url:
            if self._batch_mode_visible:
                raw_batch = self.txt_batch.get("1.0", "end").strip()
                if raw_batch:
                    self._on_batch_start_now()
                    return
            messagebox.showwarning("No Link", "Please paste or enter a video/audio link first.")
            return
        self.entry_url.delete(0, "end")
        self.card_preview.grid_remove()
        self.lbl_bar_icon.configure(text="🔗", text_color=TEXT_SECONDARY)
        self._do_add(url, force_start_now=True)

    def _on_add_queue_click(self):
        url = self.entry_url.get().strip()
        if not url:
            if self._batch_mode_visible:
                raw_batch = self.txt_batch.get("1.0", "end").strip()
                if raw_batch:
                    self._on_batch_add_queue()
                    return
            messagebox.showwarning("No Link", "Please paste or enter a video/audio link first.")
            return
        self.entry_url.delete(0, "end")
        self.card_preview.grid_remove()
        self.lbl_bar_icon.configure(text="🔗", text_color=TEXT_SECONDARY)
        self._do_add(url, force_start_now=False)

    def _on_batch_add_queue(self):
        raw = self.txt_batch.get("1.0", "end").strip()
        if not raw:
            messagebox.showwarning("No Input", "Please enter at least one link in the batch box.")
            return
        self.txt_batch.delete("1.0", "end")
        self._do_add(raw, force_start_now=False)

    def _on_batch_start_now(self):
        raw = self.txt_batch.get("1.0", "end").strip()
        if not raw:
            messagebox.showwarning("No Input", "Please enter at least one link in the batch box.")
            return
        self.txt_batch.delete("1.0", "end")
        self._do_add(raw, force_start_now=True)

    def _add_files(self):
        files = filedialog.askopenfilenames(
            title="Select Audio/Video Files",
            filetypes=[
                ("Media files", "*.mp4 *.mkv *.avi *.mov *.mp3 *.wav *.flac *.ogg *.m4a *.webm"),
                ("All files", "*.*")
            ],
            initialdir=str(Path.home())
        )
        if files:
            self._do_add(list(files))

    def _do_add(self, sources, force_start_now: bool = False):
        export_dir = self.config.get("export_dir")
        fmt = self.config.get("output_format", "mp3")
        auto_del = self.config.get("auto_delete_source", True)
        trim_silence = self.config.get("trim_silence", True)
        organize_sub = bool(self.config.get("organize_subfolders", False))
        auto_start = True if force_start_now else bool(self.chk_autostart.get())

        def _bg():
            try:
                new_items = self.worker.add_items(
                    sources=sources,
                    output_format=fmt,
                    export_dir=export_dir,
                    auto_delete=auto_del,
                    trim_silence=trim_silence,
                    auto_start=auto_start,
                    organize_subfolders=organize_sub
                )
                if force_start_now and new_items:
                    self.worker.start_item_now(new_items[0].id)
                self.after(0, lambda: self._refresh_queue_list())
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("Add Error", str(e)))

        threading.Thread(target=_bg, daemon=True).start()

    def _start_queue(self):
        self.worker.start_queue()
        self.lbl_queue_status.configure(text="▶  Queue running…", text_color=ACCENT_YELLOW)

    def _pause_queue(self):
        self.worker.pause_queue()
        self.lbl_queue_status.configure(text="⏸  Queue paused", text_color=ACCENT_YELLOW)

    def _clear_completed(self):
        n = self.worker.clear_completed()
        self._refresh_queue_list()
        if n:
            self.lbl_queue_status.configure(
                text=f"🗑  Cleared {n} finished item(s)", text_color=TEXT_SECONDARY)

    # ── Item Actions ──────────────────────────────────────────────────────────
    def _cancel_item(self, item_id: str):
        self.worker.cancel_item(item_id)
        self.lbl_queue_status.configure(text="🚫 Track cancelled", text_color=ACCENT_RED)
        self._refresh_queue_list()

    def _start_now_item(self, item_id: str):
        self.worker.start_item_now(item_id)
        self.lbl_queue_status.configure(text="⚡ Track prioritized to run now", text_color=ACCENT)
        self._refresh_queue_list()

    def _retry_item(self, item_id: str):
        self.worker.retry_item(item_id)
        self.lbl_queue_status.configure(text="🔄 Track queued for retry", text_color=ACCENT)
        self._refresh_queue_list()

    def _remove_item(self, item_id: str):
        self.worker.remove_item(item_id)
        self._refresh_queue_list()

    def _move_up_item(self, item_id: str):
        self.worker.move_up(item_id)
        self._refresh_queue_list()

    def _move_down_item(self, item_id: str):
        self.worker.move_down(item_id)
        self._refresh_queue_list()

    # ── Queue list renderer ───────────────────────────────────────────────────
    def _refresh_queue_list(self):
        items = self.worker.get_queue_items()

        current_ids = {it.id for it in items}
        for item_id in list(self._row_widgets.keys()):
            if item_id not in current_ids:
                self._row_widgets[item_id].destroy()
                del self._row_widgets[item_id]

        if not items:
            self._empty_label.grid(row=0, column=0, pady=40)
            self.lbl_queue_count.configure(text="0 items")
            return

        self._empty_label.grid_remove()
        self.lbl_queue_count.configure(text=f"{len(items)} item(s)")

        for idx, item in enumerate(items):
            if item.id in self._row_widgets:
                self._row_widgets[item.id].refresh(item)
                self._row_widgets[item.id].grid(row=idx, column=0, sticky="ew", pady=4)
            else:
                w = QueueRowWidget(
                    self.scroll_frame,
                    item=item,
                    on_cancel_cb=self._cancel_item,
                    on_start_now_cb=self._start_now_item,
                    on_retry_cb=self._retry_item,
                    on_remove_cb=self._remove_item,
                    on_move_up_cb=self._move_up_item,
                    on_move_down_cb=self._move_down_item,
                )
                w.grid(row=idx, column=0, sticky="ew", pady=4)
                self._row_widgets[item.id] = w

    # ── Event poller ──────────────────────────────────────────────────────────
    def _poll_events(self):
        try:
            while True:
                evt = self.event_q.get_nowait()
                self._handle_event(evt)
        except queue.Empty:
            pass
        self.after(250, self._poll_events)

    def _handle_event(self, evt: Dict[str, Any]):
        name = evt.get("event", "")

        if name == "DUPLICATES_DETECTED":
            count = evt.get("count", 0)
            self._show_duplicate_alert(count)

        if name in (
            "ITEMS_ADDED", "ITEM_STARTED", "ITEM_PROGRESS",
            "ITEM_COMPLETED", "ITEM_FAILED", "ITEM_CANCELLED",
            "ITEM_PRIORITIZED", "ITEM_RETRIED", "ITEM_REMOVED",
            "QUEUE_REORDERED", "QUEUE_CLEARED"
        ):
            self._refresh_queue_list()

        if name == "QUEUE_IDLE":
            self.lbl_queue_status.configure(
                text="🎉  All conversions completed! Output saved to destination folder.", text_color=ACCENT)
            if self.config.get("sound_notifications", True) and WINSOUND_AVAILABLE:
                try:
                    winsound.MessageBeep(winsound.MB_ICONASTERISK)
                except Exception:
                    pass
            self._refresh_queue_list()
        elif name == "ITEM_STARTED":
            item_data = evt.get("item", {})
            title = item_data.get("title", "")[:40]
            self.lbl_queue_status.configure(
                text=f"⚙️  Processing: {title}…", text_color=ACCENT_YELLOW)
        elif name == "ITEM_PROGRESS":
            item_data = evt.get("item", {})
            pct = int(item_data.get("progress", 0))
            title = item_data.get("title", "")[:30]
            msg = evt.get("message", "")
            self.lbl_queue_status.configure(
                text=f"⚙️  {title} — {pct}% ({msg})", text_color=ACCENT_YELLOW)
        elif name == "ITEM_COMPLETED":
            item_data = evt.get("item", {})
            title = item_data.get("title", "")[:40]
            self.lbl_queue_status.configure(
                text=f"✅  Done: {title}", text_color=ACCENT)
        elif name == "ITEM_CANCELLED":
            self.lbl_queue_status.configure(
                text="🚫  Track cancelled — next pending track will proceed", text_color=ACCENT_RED)


# ═══════════════════════════════════════════════════════════════════════════════
#  HistoryTab
# ═══════════════════════════════════════════════════════════════════════════════
class HistoryTab(ctk.CTkFrame):
    def __init__(self, master, db: HistoryDB, **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self.db = db
        self._build()
        self.refresh()

    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Toolbar
        toolbar = ctk.CTkFrame(self, fg_color=CARD_BG, corner_radius=10, height=48)
        toolbar.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 6))
        toolbar.grid_propagate(False)

        ctk.CTkLabel(
            toolbar, text="📚  Conversion Library",
            font=ctk.CTkFont(size=14, weight="bold"), text_color=ACCENT, anchor="w"
        ).pack(side="left", padx=14, pady=8)

        ctk.CTkButton(
            toolbar, text="🔄 Refresh", width=90, height=28,
            fg_color=BORDER_COLOR, hover_color="#2E3148",
            font=ctk.CTkFont(size=11),
            command=self.refresh
        ).pack(side="right", padx=8, pady=10)

        ctk.CTkButton(
            toolbar, text="🗑 Clear History", width=105, height=28,
            fg_color="#3A1A1A", hover_color="#4A2222",
            font=ctk.CTkFont(size=11),
            command=self._clear_all
        ).pack(side="right", padx=(0, 4), pady=10)

        # Scroll list
        self.scroll_frame = ctk.CTkScrollableFrame(
            self, fg_color="transparent",
            scrollbar_button_color=BORDER_COLOR,
            scrollbar_button_hover_color=ACCENT
        )
        self.scroll_frame.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 10))
        self.scroll_frame.grid_columnconfigure(0, weight=1)

    def refresh(self):
        for w in self.scroll_frame.winfo_children():
            w.destroy()

        records = self.db.get_all_records()

        if not records:
            lbl = ctk.CTkLabel(
                self.scroll_frame,
                text="No conversion history yet.\nCompleted vocal extractions will appear here.",
                font=ctk.CTkFont(size=13), text_color=TEXT_SECONDARY
            )
            lbl.grid(row=0, column=0, pady=40)
            return

        for idx, rec in enumerate(records):
            self._add_history_row(idx, rec)

    def _add_history_row(self, idx: int, rec: Dict[str, Any]):
        row = ctk.CTkFrame(self.scroll_frame, fg_color=CARD_BG, corner_radius=10)
        row.grid(row=idx, column=0, sticky="ew", pady=4)
        row.grid_columnconfigure(1, weight=1)

        fmt = str(rec.get("output_format", "mp3")).upper()
        fmt_icon = "🎵" if fmt == "MP3" else "🎬"
        ctk.CTkLabel(row, text=fmt_icon, font=ctk.CTkFont(size=22), width=36).grid(
            row=0, column=0, rowspan=2, padx=(12, 6), pady=10, sticky="ns")

        title = str(rec.get("title", "Unknown"))
        title_disp = title[:68] + "…" if len(title) > 68 else title
        ctk.CTkLabel(
            row, text=title_disp,
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=TEXT_PRIMARY, anchor="w"
        ).grid(row=0, column=1, sticky="w", padx=4, pady=(10, 1))

        date_str = str(rec.get("created_at", ""))[:16]
        dur_str = fmt_duration(float(rec.get("duration_sec") or 0))
        size_str = fmt_size(int(rec.get("file_size_bytes") or 0))
        src_type = str(rec.get("source_type", "file")).upper()
        meta = f"{date_str}  •  {dur_str}  •  {size_str}  •  {fmt}  •  {src_type}"
        ctk.CTkLabel(
            row, text=meta,
            font=ctk.CTkFont(size=11), text_color=TEXT_SECONDARY, anchor="w"
        ).grid(row=1, column=1, sticky="w", padx=4, pady=(0, 10))

        btn_frame = ctk.CTkFrame(row, fg_color="transparent")
        btn_frame.grid(row=0, column=2, rowspan=2, padx=(4, 12), pady=10)

        output_path = str(rec.get("output_path", ""))
        rec_id = int(rec.get("id", 0))

        if output_path and Path(output_path).exists():
            ctk.CTkButton(
                btn_frame, text="▶ Play", width=68, height=28,
                fg_color="#1B4D3E", hover_color="#246050",
                font=ctk.CTkFont(size=11),
                command=lambda p=output_path: play_file(p)
            ).pack(side="left", padx=(0, 4))

            ctk.CTkButton(
                btn_frame, text="📂 Folder", width=68, height=28,
                fg_color=BORDER_COLOR, hover_color="#2E3148",
                font=ctk.CTkFont(size=11),
                command=lambda p=output_path: open_in_folder(p)
            ).pack(side="left", padx=(0, 4))

        ctk.CTkButton(
            btn_frame, text="🗑", width=34, height=28,
            fg_color="#3A1A1A", hover_color="#4A2222",
            font=ctk.CTkFont(size=11),
            command=lambda rid=rec_id: self._delete_record(rid)
        ).pack(side="left")

    def _delete_record(self, record_id: int):
        if messagebox.askyesno("Delete Record", "Remove this entry from history?"):
            self.db.delete_record(record_id)
            self.refresh()

    def _clear_all(self):
        if messagebox.askyesno("Clear History", "Delete ALL conversion history? Output files are preserved on disk."):
            self.db.clear_all()
            self.refresh()


# ═══════════════════════════════════════════════════════════════════════════════
#  SettingsTab
# ═══════════════════════════════════════════════════════════════════════════════
class SettingsTab(ctk.CTkScrollableFrame):
    def __init__(self, master, config: ConfigManager, **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self.config = config
        self._build()

    def _build(self):
        self.grid_columnconfigure(0, weight=1)

        # ── Export folder ─────────────────────────────────────────────────────
        card1 = self._make_card("📁  Default Export Folder", row=0)
        card1.grid_columnconfigure(0, weight=1)
        self.lbl_dir = ctk.CTkLabel(
            card1,
            text=self.config.get("export_dir"),
            font=ctk.CTkFont(size=12), text_color=ACCENT, anchor="w", wraplength=440
        )
        self.lbl_dir.grid(row=0, column=0, sticky="w", padx=14, pady=(4, 10))

        ctk.CTkButton(
            card1, text="📂 Open Folder", width=110, height=30,
            fg_color=BORDER_COLOR, hover_color="#2E3148",
            font=ctk.CTkFont(size=12),
            command=lambda: open_in_folder(self.config.get("export_dir"))
        ).grid(row=0, column=1, padx=(0, 6), pady=(4, 10))

        ctk.CTkButton(
            card1, text="Change Folder", width=110, height=30,
            fg_color=BORDER_COLOR, hover_color="#2E3148",
            font=ctk.CTkFont(size=12),
            command=self._pick_dir
        ).grid(row=0, column=2, padx=(0, 14), pady=(4, 10))

        # ── Default format ────────────────────────────────────────────────────
        card2 = self._make_card("🎵  Default Output Format", row=1)
        self.seg_fmt = ctk.CTkSegmentedButton(
            card2,
            values=["Audio (MP3)", "Video (MP4)"],
            font=ctk.CTkFont(size=12),
            selected_color=ACCENT, selected_hover_color=ACCENT_HOVER,
            unselected_color=BORDER_COLOR, unselected_hover_color="#2E3148",
            fg_color=BORDER_COLOR, text_color=TEXT_PRIMARY,
            command=self._on_fmt_change
        )
        fmt = self.config.get("output_format", "mp3")
        self.seg_fmt.set("Audio (MP3)" if fmt == "mp3" else "Video (MP4)")
        self.seg_fmt.grid(row=0, column=0, sticky="w", padx=14, pady=(4, 12))

        # ── Smart Music Gap Trimming ──────────────────────────────────────────
        card3 = self._make_card("✂️  Smart Music Gap Trimmer (Dead-Air Auto-Cutter)", row=2)
        self.chk_trim = ctk.CTkCheckBox(
            card3,
            text="Automatically detect & compress long instrumental silences (harmonium, tabla intros) down to 1.5s natural pauses",
            font=ctk.CTkFont(size=12), text_color=TEXT_PRIMARY,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, border_color=BORDER_COLOR,
            command=self._on_trim_change
        )
        if self.config.get("trim_silence", True):
            self.chk_trim.select()
        self.chk_trim.grid(row=0, column=0, sticky="w", padx=14, pady=(4, 12))

        # ── Auto-delete ───────────────────────────────────────────────────────
        card4 = self._make_card("🗑  Auto-Delete Source Media", row=3)
        self.chk_autodel = ctk.CTkCheckBox(
            card4,
            text="Delete downloaded / source file after successful vocal extraction (zero clutter)",
            font=ctk.CTkFont(size=12), text_color=TEXT_PRIMARY,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, border_color=BORDER_COLOR,
            command=self._on_autodel_change
        )
        if self.config.get("auto_delete_source", True):
            self.chk_autodel.select()
        self.chk_autodel.grid(row=0, column=0, sticky="w", padx=14, pady=(4, 12))

        # ── Format Subfolders ─────────────────────────────────────────────────
        card5 = self._make_card("📁  Format Subfolder Organization", row=4)
        self.chk_subfolders = ctk.CTkCheckBox(
            card5,
            text="Automatically organize exports into dedicated 'Vocals_Audio/' and 'Vocals_Video/' subfolders",
            font=ctk.CTkFont(size=12), text_color=TEXT_PRIMARY,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, border_color=BORDER_COLOR,
            command=self._on_subfolder_change
        )
        if self.config.get("organize_subfolders", False):
            self.chk_subfolders.select()
        self.chk_subfolders.grid(row=0, column=0, sticky="w", padx=14, pady=(4, 12))

        # ── Completion Chime ──────────────────────────────────────────────────
        card6 = self._make_card("🔔  Completion Chime & Sound Alerts", row=5)
        self.chk_sound = ctk.CTkCheckBox(
            card6,
            text="Play gentle system chime when queue conversions complete",
            font=ctk.CTkFont(size=12), text_color=TEXT_PRIMARY,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, border_color=BORDER_COLOR,
            command=self._on_sound_change
        )
        if self.config.get("sound_notifications", True):
            self.chk_sound.select()
        self.chk_sound.grid(row=0, column=0, sticky="w", padx=14, pady=(4, 12))

        # ── Hardware stats ────────────────────────────────────────────────────
        card7 = self._make_card("🔧  Active Hardware Throttling (Protected Mode)", row=6)
        hw_text = (
            "• CPU threads capped: 2 (2 cores reserved for Windows & Browser)\n"
            "• Process priority: BELOW_NORMAL_PRIORITY_CLASS (zero stutter)\n"
            "• Sequential FIFO queue: 1 track at a time (zero RAM spike)\n"
            "• Temp directory: automatically purged to 0 bytes when idle\n"
            "• RAM: gc.collect() + WAV buffer purge after each item\n"
            "• Deduplication: active (duplicate links rejected automatically)"
        )
        ctk.CTkLabel(
            card7, text=hw_text,
            font=ctk.CTkFont(family="Consolas", size=11),
            text_color=TEXT_SECONDARY, justify="left", anchor="w"
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(4, 12))

        # ── About ─────────────────────────────────────────────────────────────
        card8 = self._make_card("ℹ️  About PureVoice Studio Pro", row=7)
        about_text = (
            f"{APP_NAME}  v{APP_VERSION}\n"
            "Local AI Vocal Isolation & Smart Music Trimmer.\n"
            "Model: UVR-MDX-NET-Voc_FT (ONNX)  •  Runs 100% offline\n"
            "Built for Abdaal's Islamic YouTube Channel — Qawwalis, Naats, Ghazals"
        )
        ctk.CTkLabel(
            card8, text=about_text,
            font=ctk.CTkFont(size=12),
            text_color=TEXT_SECONDARY, justify="left", anchor="w"
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(4, 12))

    def _make_card(self, title: str, row: int) -> ctk.CTkFrame:
        wrapper = ctk.CTkFrame(self, fg_color="transparent")
        wrapper.grid(row=row, column=0, sticky="ew", padx=16, pady=(8, 0))
        wrapper.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            wrapper, text=title,
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=ACCENT, anchor="w"
        ).grid(row=0, column=0, sticky="w", pady=(0, 2))

        card = ctk.CTkFrame(wrapper, fg_color=CARD_BG, corner_radius=10)
        card.grid(row=1, column=0, sticky="ew")
        card.grid_columnconfigure(0, weight=1)
        return card

    def _pick_dir(self):
        d = filedialog.askdirectory(title="Choose Export Folder",
                                     initialdir=self.config.get("export_dir"))
        if d:
            self.config.set("export_dir", d)
            self.lbl_dir.configure(text=d)

    def _on_fmt_change(self, value):
        self.config.set("output_format", "mp3" if "MP3" in value else "mp4")

    def _on_trim_change(self):
        self.config.set("trim_silence", bool(self.chk_trim.get()))

    def _on_autodel_change(self):
        self.config.set("auto_delete_source", bool(self.chk_autodel.get()))

    def _on_subfolder_change(self):
        self.config.set("organize_subfolders", bool(self.chk_subfolders.get()))

    def _on_sound_change(self):
        self.config.set("sound_notifications", bool(self.chk_sound.get()))


# ═══════════════════════════════════════════════════════════════════════════════
#  Main Application Window
# ═══════════════════════════════════════════════════════════════════════════════
class PureVoiceApp(ctk.CTk):
    def __init__(self):
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")
        super().__init__()

        self.config_mgr = ConfigManager()
        self._setup_window()
        self._setup_backend()
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _setup_window(self):
        self.title(f"{APP_NAME}  •  {APP_SUBTITLE}")
        geom = self.config_mgr.get("window_geometry", "1120x760")
        self.geometry(geom)
        self.minsize(860, 600)

        # Center on screen
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        try:
            ww, wh = map(int, geom.split("x"))
        except Exception:
            ww, wh = 1120, 760
        x = max(0, (sw - ww) // 2)
        y = max(0, (sh - wh) // 2)
        self.geometry(f"{ww}x{wh}+{x}+{y}")

        self.configure(fg_color=DARK_BG)

        # Set process application ID for taskbar icon separation on Windows
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("purevoice.studio.pro.v2")
            except Exception:
                pass

        # Set window and taskbar icon
        try:
            if ICON_ICO.exists():
                self.iconbitmap(default=str(ICON_ICO))
        except Exception as e:
            logger.debug(f"Could not set iconbitmap: {e}")

        try:
            icon_source = ICON_PNG_256 if ICON_PNG_256.exists() else ICON_PNG
            if icon_source.exists() and PIL_AVAILABLE:
                from PIL import ImageTk
                p_img = Image.open(str(icon_source))
                self._app_icon_photo = ImageTk.PhotoImage(p_img)
                self.iconphoto(True, self._app_icon_photo)
            elif ICON_PNG.exists():
                img = tk.PhotoImage(file=str(ICON_PNG))
                self.iconphoto(True, img)
        except Exception as e:
            logger.debug(f"Could not set iconphoto: {e}")

    def _setup_backend(self):
        self.history_db = HistoryDB(db_path=str(DB_PATH))
        self.event_q: queue.Queue = queue.Queue(maxsize=512)
        auto_start = self.config_mgr.get("auto_start", True)
        self.worker = QueueWorker(
            history_db=self.history_db,
            event_queue=self.event_q,
            auto_start=auto_start
        )

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # ── Top header bar ────────────────────────────────────────────────────
        header = ctk.CTkFrame(self, fg_color=CARD_BG, corner_radius=0, height=56)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_propagate(False)
        header.grid_columnconfigure(1, weight=1)

        # Icon thumbnail or emoji
        try:
            icon_source = ICON_PNG_256 if ICON_PNG_256.exists() else ICON_PNG
            if icon_source.exists() and PIL_AVAILABLE:
                pil_img = Image.open(str(icon_source)).convert("RGBA").resize((38, 38), Image.Resampling.LANCZOS)
                self._header_icon = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(38, 38))
                lbl_icon = ctk.CTkLabel(header, image=self._header_icon, text="")
                lbl_icon.grid(row=0, column=0, padx=(16, 8), pady=9)
            else:
                ctk.CTkLabel(header, text="🎙", font=ctk.CTkFont(size=26)).grid(row=0, column=0, padx=(16, 8), pady=10)
        except Exception:
            ctk.CTkLabel(header, text="🎙", font=ctk.CTkFont(size=26)).grid(row=0, column=0, padx=(16, 8), pady=10)

        # Title & Subtitle
        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.grid(row=0, column=1, sticky="w", pady=6)

        ctk.CTkLabel(
            title_box,
            text=APP_NAME,
            font=ctk.CTkFont(size=17, weight="bold"),
            text_color=TEXT_PRIMARY
        ).pack(anchor="w")

        ctk.CTkLabel(
            title_box,
            text=APP_SUBTITLE,
            font=ctk.CTkFont(size=10),
            text_color=ACCENT_CYAN
        ).pack(anchor="w")

        # Status badge
        ctk.CTkLabel(
            header,
            text="Offline • No GPU Required",
            font=ctk.CTkFont(size=11),
            text_color=TEXT_SECONDARY
        ).grid(row=0, column=2, sticky="e", padx=(0, 10), pady=10)

        self.lbl_status_dot = ctk.CTkLabel(
            header, text="● READY",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=ACCENT
        )
        self.lbl_status_dot.grid(row=0, column=3, sticky="e", padx=(0, 16), pady=10)

        # ── Tab view ──────────────────────────────────────────────────────────
        self.tabview = ctk.CTkTabview(
            self,
            fg_color=DARK_BG,
            segmented_button_fg_color=CARD_BG,
            segmented_button_selected_color=ACCENT,
            segmented_button_selected_hover_color=ACCENT_HOVER,
            segmented_button_unselected_color=CARD_BG,
            segmented_button_unselected_hover_color=BORDER_COLOR,
            text_color=TEXT_PRIMARY,
            corner_radius=0
        )
        self.tabview.grid(row=1, column=0, sticky="nsew")

        self.tabview.add("  🎵 Queue  ")
        self.tabview.add("  📚 Library  ")
        self.tabview.add("  ⚙️ Settings  ")

        self.tabview.tab("  🎵 Queue  ").grid_columnconfigure(0, weight=1)
        self.tabview.tab("  🎵 Queue  ").grid_rowconfigure(0, weight=1)
        self.tabview.tab("  📚 Library  ").grid_columnconfigure(0, weight=1)
        self.tabview.tab("  📚 Library  ").grid_rowconfigure(0, weight=1)
        self.tabview.tab("  ⚙️ Settings  ").grid_columnconfigure(0, weight=1)

        # Tabs
        self.queue_tab = QueueTab(
            self.tabview.tab("  🎵 Queue  "),
            worker=self.worker,
            config=self.config_mgr,
            event_q=self.event_q
        )
        self.queue_tab.grid(row=0, column=0, sticky="nsew")

        self.history_tab = HistoryTab(
            self.tabview.tab("  📚 Library  "),
            db=self.history_db
        )
        self.history_tab.grid(row=0, column=0, sticky="nsew")

        self.settings_tab = SettingsTab(
            self.tabview.tab("  ⚙️ Settings  "),
            config=self.config_mgr
        )
        self.settings_tab.grid(row=0, column=0, sticky="nsew")

        self.tabview.configure(command=self._on_tab_change)

    def _on_tab_change(self):
        selected = self.tabview.get()
        if "Library" in selected:
            self.history_tab.refresh()

    def _on_close(self):
        self.config_mgr.set("window_geometry", self.geometry().split("+")[0])
        try:
            self.worker.stop()
        except Exception:
            pass
        self.destroy()


# ═══════════════════════════════════════════════════════════════════════════════
#  Entry Point
# ═══════════════════════════════════════════════════════════════════════════════
def main():
    try:
        import psutil
        p = psutil.Process()
        p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    except Exception as e:
        logger.debug(f"Could not set process priority: {e}")

    try:
        import torch
        torch.set_num_threads(2)
    except Exception:
        pass

    app = PureVoiceApp()
    app.mainloop()
    gc.collect()


if __name__ == "__main__":
    main()
