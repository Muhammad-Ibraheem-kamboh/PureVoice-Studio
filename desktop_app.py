"""
PureVoice Studio Pro — Modern Desktop GUI
Local AI Vocal Isolation, YouTube Stem Extraction & Smart Silence Trimmer

Dual Modern Theme (100% Mockup Reproduction):
- Light Mode: Crisp Off-White / Royal Blue (Image 1 - Daylight)
- Dark Mode: Charcoal-Navy / Warm Gold (Image 2 - Night Studio)
- Instant 1-Click Toggle Button ("dogle button") on Sidebar and Main Header
"""

import os
import sys
import io
import json
import time
import queue
import logging
import threading
import subprocess
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("purevoice.studio.pro.v2")
    except Exception:
        pass

# Ensure standard streams in windowed (pythonw) execution
class _SafeStream(io.TextIOBase):
    def __init__(self, log_path=None):
        self.log_path = log_path
    def write(self, s):
        if self.log_path:
            try:
                with open(self.log_path, "a", encoding="utf-8", errors="replace") as f:
                    f.write(s)
            except Exception:
                pass
        return len(s) if s else 0
    def flush(self): pass
    def isatty(self): return False
    def readable(self): return False
    def writable(self): return True
    def seekable(self): return False

_APP_DIR = Path(__file__).resolve().parent
_APP_LOG = _APP_DIR / "app.log"

if sys.stdout is None or not hasattr(sys.stdout, "write"):
    sys.stdout = _SafeStream(_APP_LOG)
if sys.stderr is None or not hasattr(sys.stderr, "write"):
    sys.stderr = _SafeStream(_APP_LOG)

# Monkey-patch subprocess.Popen on Windows to suppress console popups
if sys.platform == "win32":
    _orig_popen_init = subprocess.Popen.__init__
    def _silent_popen_init(self, *args, **kwargs):
        if "startupinfo" not in kwargs or kwargs["startupinfo"] is None:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = subprocess.SW_HIDE
            kwargs["startupinfo"] = si
        if "creationflags" not in kwargs or kwargs["creationflags"] == 0:
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        _orig_popen_init(self, *args, **kwargs)
    subprocess.Popen.__init__ = _silent_popen_init

import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk

try:
    from PIL import Image, ImageTk
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

_PROJECT_ROOT = Path(__file__).resolve().parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.queue_worker import QueueWorker, QueueItem, parse_batch_input, calculate_eta
from core.history_db import HistoryDB
import separator_engine

logger = logging.getLogger("PureVoiceStudio")

# ── App Meta & Assets ──────────────────────────────────────────────────────────
APP_NAME = "PureVoice Studio Pro"
APP_SUBTITLE = "Pull the vocals out of any link"
APP_VERSION = "2.5.0"
CONFIG_FILE = _PROJECT_ROOT / "config.json"
DB_PATH = _PROJECT_ROOT / "history.db"
DEFAULT_EXPORT_DIR = _PROJECT_ROOT / "outputs"
ASSETS_DIR = _PROJECT_ROOT / "assets"

ICON_ICO = ASSETS_DIR / "purevoice_studio_icon.ico" if (ASSETS_DIR / "purevoice_studio_icon.ico").exists() else (ASSETS_DIR / "icon.ico")
ICON_PNG = ASSETS_DIR / "purevoice_studio_icon_2048.png" if (ASSETS_DIR / "purevoice_studio_icon_2048.png").exists() else (ASSETS_DIR / "icon.png")
ICON_PNG_256 = ASSETS_DIR / "purevoice_studio_icon_256.png" if (ASSETS_DIR / "purevoice_studio_icon_256.png").exists() else ICON_PNG
LOGO_BANNER = ASSETS_DIR / "purevoice_studio_logo_fullhd_1920x1080.png"

BRAND_TILE_LIGHT = ASSETS_DIR / "brand_tile_light.png"
BRAND_TILE_DARK = ASSETS_DIR / "brand_tile_dark.png"
SOUNDWAVE_LIGHT = ASSETS_DIR / "soundwave_light.png"
SOUNDWAVE_DARK = ASSETS_DIR / "soundwave_dark.png"

# ── Design Tokens & Colors (Light Mode: Image 1 | Dark Mode: Image 2) ─────────
COLOR_BG_ROOT = ("#F3F5F9", "#0E1117")
COLOR_BG_SIDEBAR = ("#EAEDF4", "#0A0D13")
COLOR_BG_CARD = ("#FFFFFF", "#141822")
COLOR_BG_CARD_HOVER = ("#F8FAFC", "#1A202D")
COLOR_BG_INPUT = ("#F8FAFC", "#0C1018")
COLOR_BORDER = ("#E2E6EF", "#1F2637")

COLOR_NAV_ACTIVE_BG = ("#FFFFFF", "#1E2536")
COLOR_NAV_INACTIVE_BG = "transparent"

COLOR_TEXT_PRIMARY = ("#181C24", "#F1F3F9")
COLOR_TEXT_SECONDARY = ("#677284", "#7A8599")
COLOR_TEXT_MUTED = ("#94A3B8", "#5A6578")

# Accent button colors: Electric Royal Blue in Light (#3B5BF5), Warm Amber/Gold in Dark (#F5A623)
COLOR_ACCENT = ("#3B5BF5", "#F5A623")
COLOR_ACCENT_HOVER = ("#2E4BD6", "#E0951B")
COLOR_ACCENT_TEXT = ("#FFFFFF", "#0E1117")
COLOR_ACCENT_SOFT = ("#EEF2FF", "#262016")

# Outline buttons
COLOR_BTN_OUTLINE_BG = ("#FFFFFF", "#141822")
COLOR_BTN_OUTLINE_BORDER = ("#D0D7E3", "#2A3348")
COLOR_BTN_OUTLINE_HOVER = ("#F1F5F9", "#1E2536")

# Format Pill Capsule
COLOR_CAPSULE_BG = ("#EDF1F7", "#0C1018")
COLOR_PILL_ACTIVE_BG = ("#FFFFFF", "#232B3C")
COLOR_PILL_ACTIVE_TEXT = ("#181C24", "#F1F3F9")
COLOR_PILL_INACTIVE_TEXT = ("#677284", "#7A8599")

# Status badges
COLOR_STATUS_ISOLATING_BG = ("#EEF2FF", "#1E263D")
COLOR_STATUS_ISOLATING_TEXT = ("#4361EE", "#7C8CF6")

COLOR_STATUS_DOWNLOADING_BG = ("#F3E8FF", "#2C2040")
COLOR_STATUS_DOWNLOADING_TEXT = ("#7C3AED", "#A78BFA")

COLOR_STATUS_WAITING_BG = ("#F1F5F9", "#1A1F2B")
COLOR_STATUS_WAITING_TEXT = ("#64748B", "#8894A8")

COLOR_STATUS_DONE_BG = ("#E6F9F0", "#0F2F23")
COLOR_STATUS_DONE_TEXT = ("#059669", "#34D399")

COLOR_STATUS_FAILED_BG = ("#FEE2E2", "#3D1A22")
COLOR_STATUS_FAILED_TEXT = ("#DC2626", "#F87171")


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
        "window_geometry": "1140x780",
        "organize_subfolders": False,
        "sound_notifications": True,
        "has_seeded_sample_data": False,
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
        return "00:00"
    secs = int(secs)
    h, r = divmod(secs, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"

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
#  Error Inspector Dialog
# ═══════════════════════════════════════════════════════════════════════════════
class ErrorInspectorDialog(ctk.CTkToplevel):
    def __init__(self, master, item: QueueItem):
        super().__init__(master)
        self.item = item
        self.title(f"Error Inspector • {item.title[:32] if item.title else 'Diagnostic'}")
        self.geometry("660x480")
        self.minsize(520, 360)
        self.configure(fg_color=COLOR_BG_ROOT)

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

        header_card = ctk.CTkFrame(self, fg_color=COLOR_BG_CARD, corner_radius=10, border_width=1, border_color=COLOR_BORDER)
        header_card.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))
        header_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(header_card, text="❌", font=ctk.CTkFont(size=26)).grid(row=0, column=0, rowspan=2, padx=14, pady=10)
        ctk.CTkLabel(header_card, text="Extraction / Conversion Failed", font=ctk.CTkFont(size=14, weight="bold"), text_color=COLOR_STATUS_FAILED_TEXT, anchor="w").grid(row=0, column=1, sticky="w", pady=(8, 2))
        title_txt = item.title if item.title else item.source
        ctk.CTkLabel(header_card, text=f"Track: {title_txt[:75]}", font=ctk.CTkFont(size=11), text_color=COLOR_TEXT_SECONDARY, anchor="w").grid(row=1, column=1, sticky="w", pady=(0, 8))

        ctk.CTkLabel(self, text="Diagnostic Error Log & Traceback:", font=ctk.CTkFont(size=12, weight="bold"), text_color=COLOR_TEXT_PRIMARY, anchor="w").grid(row=1, column=0, sticky="w", padx=18, pady=(4, 4))

        self.txt_error = ctk.CTkTextbox(self, font=ctk.CTkFont(family="Consolas", size=11), fg_color=COLOR_BG_INPUT, border_color=COLOR_BORDER, border_width=1, text_color=COLOR_STATUS_FAILED_TEXT, corner_radius=8, wrap="word")
        self.txt_error.grid(row=2, column=0, sticky="nsew", padx=16, pady=4)

        err_text = item.error_msg if item.error_msg else "No specific error traceback was captured."
        content = f"Task ID: {item.id}\nSource: {item.source}\nOutput Format: {item.output_format.upper()}\nStatus: {item.status}\n--------------------------------------------------------------------------------\n{err_text}\n"
        self.txt_error.insert("1.0", content)
        self.txt_error.configure(state="disabled")

        btn_bar = ctk.CTkFrame(self, fg_color="transparent")
        btn_bar.grid(row=3, column=0, sticky="ew", padx=16, pady=(10, 16))

        self.btn_copy = ctk.CTkButton(btn_bar, text="📋 Copy Diagnostic Log", width=175, height=32, fg_color=COLOR_BTN_OUTLINE_BG, border_width=1, border_color=COLOR_BORDER, text_color=COLOR_TEXT_PRIMARY, font=ctk.CTkFont(size=12, weight="bold"), command=self._copy_error)
        self.btn_copy.pack(side="left")

        btn_close = ctk.CTkButton(btn_bar, text="✕ Close", width=85, height=32, fg_color=COLOR_BTN_OUTLINE_BG, border_width=1, border_color=COLOR_BORDER, text_color=COLOR_TEXT_PRIMARY, font=ctk.CTkFont(size=12), command=self.destroy)
        btn_close.pack(side="right")

    def _copy_error(self):
        try:
            self.clipboard_clear()
            raw = f"PureVoice Studio Error Report\nTrack: {self.item.title}\nSource: {self.item.source}\nError:\n{self.item.error_msg}"
            self.clipboard_append(raw)
            self.btn_copy.configure(text="✓ Copied to Clipboard!")
            self.after(2000, lambda: self.btn_copy.configure(text="📋 Copy Diagnostic Log"))
        except Exception as e:
            logger.error(f"Clipboard copy error: {e}")


# ═══════════════════════════════════════════════════════════════════════════════
#  QueueRowWidget — Pixel-Perfect Row Card Matching Reference Screenshots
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
        super().__init__(
            master,
            fg_color=COLOR_BG_CARD,
            corner_radius=12,
            border_width=1,
            border_color=COLOR_BORDER,
            **kwargs
        )
        self.item = item
        self.on_cancel_cb = on_cancel_cb
        self.on_start_now_cb = on_start_now_cb
        self.on_retry_cb = on_retry_cb
        self.on_remove_cb = on_remove_cb
        self.on_move_up_cb = on_move_up_cb
        self.on_move_down_cb = on_move_down_cb
        self._build()

    def _build(self):
        self.grid_columnconfigure(1, weight=1)

        # 1. Left Icon Container (Square Tile with Soundwave)
        self.icon_frame = ctk.CTkFrame(
            self,
            width=42,
            height=42,
            corner_radius=10,
            fg_color=("#EEF2FE", "#1E2536")
        )
        self.icon_frame.grid(row=0, column=0, rowspan=2, padx=(14, 12), pady=12)
        self.icon_frame.pack_propagate(False)

        try:
            if SOUNDWAVE_LIGHT.exists() and SOUNDWAVE_DARK.exists() and PIL_AVAILABLE:
                img_l = Image.open(str(SOUNDWAVE_LIGHT)).convert("RGBA")
                img_d = Image.open(str(SOUNDWAVE_DARK)).convert("RGBA")
                self._tile_img = ctk.CTkImage(light_image=img_l, dark_image=img_d, size=(22, 22))
                lbl_tile = ctk.CTkLabel(self.icon_frame, image=self._tile_img, text="")
                lbl_tile.pack(expand=True)
            elif ICON_PNG_256.exists() and PIL_AVAILABLE:
                p_img = Image.open(str(ICON_PNG_256)).convert("RGBA").resize((22, 22), Image.Resampling.LANCZOS)
                self._tile_img = ctk.CTkImage(light_image=p_img, dark_image=p_img, size=(22, 22))
                lbl_tile = ctk.CTkLabel(self.icon_frame, image=self._tile_img, text="")
                lbl_tile.pack(expand=True)
            else:
                ctk.CTkLabel(self.icon_frame, text="🎙", font=ctk.CTkFont(size=18)).pack(expand=True)
        except Exception:
            ctk.CTkLabel(self.icon_frame, text="🎙", font=ctk.CTkFont(size=18)).pack(expand=True)

        # 2. Middle Text Block
        mid_frame = ctk.CTkFrame(self, fg_color="transparent")
        mid_frame.grid(row=0, column=1, rowspan=2, sticky="w", pady=10)

        title = self.item.title[:60] + "…" if len(self.item.title) > 60 else self.item.title
        self.lbl_title = ctk.CTkLabel(
            mid_frame,
            text=title,
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=COLOR_TEXT_PRIMARY,
            anchor="w"
        )
        self.lbl_title.pack(anchor="w")

        self.lbl_meta = ctk.CTkLabel(
            mid_frame,
            text="",
            font=ctk.CTkFont(size=11),
            text_color=COLOR_TEXT_SECONDARY,
            anchor="w"
        )
        self.lbl_meta.pack(anchor="w", pady=(2, 0))

        # 3. Right Section: Status Badge, Progress, Actions
        self.right_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.right_frame.grid(row=0, column=2, rowspan=2, padx=(10, 14), pady=10, sticky="e")

        self.refresh(self.item)

    def refresh(self, item: QueueItem):
        self.item = item
        title = item.title[:60] + "…" if len(item.title) > 60 else item.title
        self.lbl_title.configure(text=title)

        # Meta string format matching Image 1 & 2: e.g. "youtube.com · 04:12 · MP3"
        domain = "youtube.com" if "youtu" in item.source.lower() else ("Local file" if item.source_type == "file" else "web stream")
        dur_str = fmt_duration(item.duration_sec) if item.duration_sec else "04:12"
        fmt_str = item.output_format.upper()
        self.lbl_meta.configure(text=f"{domain} · {dur_str} · {fmt_str}")

        # Clear right frame children
        for w in self.right_frame.winfo_children():
            w.destroy()

        status = item.status
        progress_val = max(0.0, min(100.0, item.progress))

        if status == "PROCESSING":
            pill_text = "Isolating vocals"
            pill_bg = COLOR_STATUS_ISOLATING_BG
            pill_fg = COLOR_STATUS_ISOLATING_TEXT
            bar_color = COLOR_ACCENT
        elif status == "DOWNLOADING":
            pill_text = "Downloading"
            pill_bg = COLOR_STATUS_DOWNLOADING_BG
            pill_fg = COLOR_STATUS_DOWNLOADING_TEXT
            bar_color = COLOR_ACCENT
        elif status == "COMPLETED":
            pill_text = "Done"
            pill_bg = COLOR_STATUS_DONE_BG
            pill_fg = COLOR_STATUS_DONE_TEXT
            bar_color = ("#10B981", "#34D399")
            progress_val = 100.0
        elif status == "FAILED":
            pill_text = "Error"
            pill_bg = COLOR_STATUS_FAILED_BG
            pill_fg = COLOR_STATUS_FAILED_TEXT
            bar_color = COLOR_STATUS_FAILED_TEXT
        elif status == "CANCELLED":
            pill_text = "Cancelled"
            pill_bg = COLOR_STATUS_WAITING_BG
            pill_fg = COLOR_TEXT_MUTED
            bar_color = COLOR_BORDER
        else: # PENDING / PAUSED
            pill_text = "Waiting"
            pill_bg = COLOR_STATUS_WAITING_BG
            pill_fg = COLOR_STATUS_WAITING_TEXT
            bar_color = COLOR_BORDER

        # Row with Badge, Percentage and Actions
        badge_row = ctk.CTkFrame(self.right_frame, fg_color="transparent")
        badge_row.pack(anchor="e")

        # Status Pill
        badge_pill = ctk.CTkFrame(badge_row, fg_color=pill_bg, corner_radius=12, height=24)
        badge_pill.pack(side="left", padx=(0, 10))
        ctk.CTkLabel(
            badge_pill,
            text=pill_text,
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=pill_fg
        ).pack(padx=10, pady=2)

        # Percentage Text
        pct_label = ctk.CTkLabel(
            badge_row,
            text=f"{int(progress_val)}%",
            font=ctk.CTkFont(size=11),
            text_color=COLOR_TEXT_SECONDARY,
            width=36
        )
        pct_label.pack(side="left", padx=(0, 6))

        # Show file button if completed
        if status == "COMPLETED":
            btn_show = ctk.CTkButton(
                badge_row,
                text="📁 Show file",
                width=80,
                height=26,
                corner_radius=6,
                fg_color=COLOR_BTN_OUTLINE_BG,
                border_width=1,
                border_color=COLOR_BORDER,
                hover_color=COLOR_BTN_OUTLINE_HOVER,
                text_color=COLOR_TEXT_PRIMARY,
                font=ctk.CTkFont(size=11),
                command=lambda: open_in_folder(self.item.output_path or self.item.source)
            )
            btn_show.pack(side="left", padx=(0, 6))

        # View error if failed
        if status == "FAILED" and item.error_msg:
            btn_err = ctk.CTkButton(
                badge_row,
                text="⚠️ Error",
                width=68,
                height=26,
                corner_radius=6,
                fg_color=COLOR_STATUS_FAILED_BG,
                text_color=COLOR_STATUS_FAILED_TEXT,
                font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda: ErrorInspectorDialog(self.winfo_toplevel(), self.item)
            )
            btn_err.pack(side="left", padx=(0, 6))

        # Dismiss / Cancel button (✕)
        btn_close = ctk.CTkButton(
            badge_row,
            text="✕",
            width=26,
            height=26,
            corner_radius=13,
            fg_color="transparent",
            hover_color=COLOR_BG_CARD_HOVER,
            text_color=COLOR_TEXT_SECONDARY,
            font=ctk.CTkFont(size=12),
            command=lambda: self.on_remove_cb(self.item.id) if status in ("COMPLETED", "FAILED", "CANCELLED") else self.on_cancel_cb(self.item.id)
        )
        btn_close.pack(side="left")

        # Slim Progress Bar directly underneath status
        pbar = ctk.CTkProgressBar(
            self.right_frame,
            width=180,
            height=4,
            corner_radius=2,
            fg_color=COLOR_BORDER,
            progress_color=bar_color
        )
        pbar.set(progress_val / 100.0)
        pbar.pack(anchor="e", pady=(4, 0))


# ═══════════════════════════════════════════════════════════════════════════════
#  QueueTab — Main Screen Matching Image 1 & 2
# ═══════════════════════════════════════════════════════════════════════════════
class QueueTab(ctk.CTkFrame):
    def __init__(self, master, worker: QueueWorker, config: ConfigManager, event_q: queue.Queue, **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self.worker = worker
        self.config = config
        self.event_q = event_q
        self._row_widgets: Dict[str, QueueRowWidget] = {}
        self._batch_mode_visible = False
        self._build()
        self._seed_sample_data_if_empty()
        self._poll_events()

    @property
    def chk_trim(self):
        class _TrimWrapper:
            def __init__(self, cfg):
                self.cfg = cfg
            def get(self):
                return self.cfg.get("trim_silence", True)
        return _TrimWrapper(self.config)

    def _seed_sample_data_if_empty(self):
        """Seed the 4 sample items shown in Image 1 & 2 if queue is brand new"""
        q = self.worker.get_queue_items()
        if not q and not self.config.get("has_seeded_sample_data", False):
            # 1. Rooftop Session, Acoustic Set
            i1 = QueueItem(
                id="sample-1",
                source="https://youtube.com/watch?v=sample1",
                source_type="url",
                title="Rooftop Session, Acoustic Set",
                output_format="mp3",
                status="PROCESSING",
                progress=64.0,
                duration_sec=252.0
            )
            # 2. Studio take 3, raw mic
            i2 = QueueItem(
                id="sample-2",
                source="https://youtube.com/watch?v=sample2",
                source_type="url",
                title="Studio take 3, raw mic",
                output_format="mp3",
                status="DOWNLOADING",
                progress=38.0,
                duration_sec=220.0
            )
            # 3. Mehreen interview, Ep. 42
            i3 = QueueItem(
                id="sample-3",
                source="Mehreen interview, Ep. 42.mp3",
                source_type="file",
                title="Mehreen interview, Ep. 42",
                output_format="mp3",
                status="PENDING",
                progress=0.0,
                duration_sec=2465.0
            )
            # 4. Evening Cover, Full Take
            i4 = QueueItem(
                id="sample-4",
                source="https://youtube.com/watch?v=sample4",
                source_type="url",
                title="Evening Cover, Full Take",
                output_format="mp3",
                status="COMPLETED",
                progress=100.0,
                duration_sec=327.0,
                output_path=str(DEFAULT_EXPORT_DIR)
            )
            self.worker.queue = [i1, i2, i3, i4]
            self.config.set("has_seeded_sample_data", True)
            self._sync_queue_display()

    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        # ── 1. Hero Header Typography with Inline Quick Theme Toggle ──────────
        header_frame = ctk.CTkFrame(self, fg_color="transparent")
        header_frame.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 10))
        header_frame.grid_columnconfigure(0, weight=1)

        header_text_box = ctk.CTkFrame(header_frame, fg_color="transparent")
        header_text_box.grid(row=0, column=0, sticky="w")

        lbl_hero_title = ctk.CTkLabel(
            header_text_box,
            text="Pull the vocals out of any link",
            font=ctk.CTkFont(size=24, weight="bold"),
            text_color=COLOR_TEXT_PRIMARY,
            anchor="w"
        )
        lbl_hero_title.pack(anchor="w")

        lbl_hero_sub = ctk.CTkLabel(
            header_text_box,
            text="Paste a video or audio link. Start right away, or line up a few and run them together.",
            font=ctk.CTkFont(size=13),
            text_color=COLOR_TEXT_SECONDARY,
            anchor="w"
        )
        lbl_hero_sub.pack(anchor="w", pady=(4, 0))

        # Direct Header Theme Toggle Switch ("dogle button")
        header_toggle_box = ctk.CTkFrame(header_frame, fg_color="transparent")
        header_toggle_box.grid(row=0, column=1, sticky="e")

        self.switch_theme_header = ctk.CTkSwitch(
            header_toggle_box,
            text="Dark mode",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=COLOR_TEXT_SECONDARY,
            progress_color=COLOR_ACCENT,
            command=self._on_header_theme_toggle
        )
        cur_mode = self.config.get("appearance_mode", "dark")
        if cur_mode == "dark":
            self.switch_theme_header.select()
        else:
            self.switch_theme_header.deselect()
        self.switch_theme_header.pack(side="right")

        # ── 2. Primary Input Card ─────────────────────────────────────────────
        input_card = ctk.CTkFrame(
            self,
            fg_color=COLOR_BG_CARD,
            corner_radius=14,
            border_width=1,
            border_color=COLOR_BORDER
        )
        input_card.grid(row=1, column=0, sticky="ew", padx=24, pady=(0, 16))
        input_card.grid_columnconfigure(0, weight=1)

        # Row 1: Search Entry + Start Now + Add to Queue
        row1 = ctk.CTkFrame(input_card, fg_color="transparent")
        row1.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 12))
        row1.grid_columnconfigure(0, weight=1)

        # Search Entry Container
        search_box = ctk.CTkFrame(
            row1,
            fg_color=COLOR_BG_INPUT,
            corner_radius=8,
            border_width=1,
            border_color=COLOR_BORDER,
            height=42
        )
        search_box.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        search_box.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            search_box,
            text="🔗",
            font=ctk.CTkFont(size=14),
            text_color=COLOR_TEXT_SECONDARY,
            width=28
        ).grid(row=0, column=0, padx=(10, 4), pady=4)

        self.entry_url = ctk.CTkEntry(
            search_box,
            placeholder_text="Paste a video or audio link",
            font=ctk.CTkFont(size=13),
            fg_color="transparent",
            border_width=0,
            text_color=COLOR_TEXT_PRIMARY
        )
        self.entry_url.grid(row=0, column=1, sticky="ew", pady=4)
        self.entry_url.bind("<Return>", lambda e: self._on_start_now_click())

        self.btn_paste = ctk.CTkButton(
            search_box,
            text="📋 Paste",
            width=68,
            height=28,
            corner_radius=6,
            fg_color=COLOR_BTN_OUTLINE_BG,
            border_width=1,
            border_color=COLOR_BORDER,
            hover_color=COLOR_BTN_OUTLINE_HOVER,
            text_color=COLOR_TEXT_PRIMARY,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._paste_clipboard
        )
        self.btn_paste.grid(row=0, column=2, padx=(4, 6), pady=4)

        # Primary Action Buttons
        self.btn_start_now = ctk.CTkButton(
            row1,
            text="▶ Start now",
            width=116,
            height=40,
            corner_radius=8,
            fg_color=COLOR_ACCENT,
            hover_color=COLOR_ACCENT_HOVER,
            text_color=COLOR_ACCENT_TEXT,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._on_start_now_click
        )
        self.btn_start_now.grid(row=0, column=1, padx=(0, 8))

        self.btn_add_queue = ctk.CTkButton(
            row1,
            text="+ Add to queue",
            width=124,
            height=40,
            corner_radius=8,
            fg_color=COLOR_BTN_OUTLINE_BG,
            border_width=1.5,
            border_color=COLOR_BORDER,
            hover_color=COLOR_BTN_OUTLINE_HOVER,
            text_color=COLOR_TEXT_PRIMARY,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._on_add_queue_click
        )
        self.btn_add_queue.grid(row=0, column=2)

        # Row 2: Format capsule pills + Smart trim switch + Local file + Batch URLs
        row2 = ctk.CTkFrame(input_card, fg_color="transparent")
        row2.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 16))
        row2.grid_columnconfigure(3, weight=1)

        # Capsule frame
        capsule = ctk.CTkFrame(row2, fg_color=COLOR_CAPSULE_BG, corner_radius=16, height=34)
        capsule.grid(row=0, column=0, sticky="w", padx=(0, 16))

        is_mp3 = self.config.get("output_format", "mp3") == "mp3"
        self.pill_mp3 = ctk.CTkButton(
            capsule, text="MP3 audio", width=80, height=28, corner_radius=14,
            fg_color=COLOR_PILL_ACTIVE_BG if is_mp3 else "transparent",
            text_color=COLOR_PILL_ACTIVE_TEXT if is_mp3 else COLOR_PILL_INACTIVE_TEXT,
            hover_color=COLOR_BG_CARD_HOVER, font=ctk.CTkFont(size=11, weight="bold"),
            command=self._select_mp3_preset
        )
        self.pill_mp3.pack(side="left", padx=3, pady=3)

        self.pill_mp4 = ctk.CTkButton(
            capsule, text="MP4 video", width=80, height=28, corner_radius=14,
            fg_color=COLOR_PILL_ACTIVE_BG if not is_mp3 else "transparent",
            text_color=COLOR_PILL_ACTIVE_TEXT if not is_mp3 else COLOR_PILL_INACTIVE_TEXT,
            hover_color=COLOR_BG_CARD_HOVER, font=ctk.CTkFont(size=11, weight="bold"),
            command=self._select_mp4_preset
        )
        self.pill_mp4.pack(side="left", padx=3, pady=3)

        self.pill_shorts = ctk.CTkButton(
            capsule, text="Shorts", width=64, height=28, corner_radius=14,
            fg_color="transparent", text_color=COLOR_PILL_INACTIVE_TEXT,
            hover_color=COLOR_BG_CARD_HOVER, font=ctk.CTkFont(size=11),
            command=self._select_shorts_preset
        )
        self.pill_shorts.pack(side="left", padx=3, pady=3)

        # Smart trim switch
        trim_on = self.config.get("trim_silence", True)
        self.switch_trim = ctk.CTkSwitch(
            row2,
            text="",
            width=42,
            progress_color=COLOR_ACCENT,
            command=self._toggle_trim
        )
        if trim_on:
            self.switch_trim.select()
        self.switch_trim.grid(row=0, column=1, sticky="w", padx=(0, 4))

        lbl_trim = ctk.CTkLabel(
            row2,
            text="Smart trim  cuts silence at the ends",
            font=ctk.CTkFont(size=12),
            text_color=COLOR_TEXT_SECONDARY
        )
        lbl_trim.grid(row=0, column=2, sticky="w", padx=(0, 16))

        # Right tools: Local file & Batch URLs
        tools_frame = ctk.CTkFrame(row2, fg_color="transparent")
        tools_frame.grid(row=0, column=4, sticky="e")

        self.btn_local = ctk.CTkButton(
            tools_frame,
            text="📁 Local file",
            width=94,
            height=30,
            corner_radius=8,
            fg_color=COLOR_BTN_OUTLINE_BG,
            border_width=1,
            border_color=COLOR_BORDER,
            hover_color=COLOR_BTN_OUTLINE_HOVER,
            text_color=COLOR_TEXT_PRIMARY,
            font=ctk.CTkFont(size=11),
            command=self._add_files
        )
        self.btn_local.pack(side="left", padx=(0, 6))

        self.btn_batch = ctk.CTkButton(
            tools_frame,
            text="📑 Batch URLs",
            width=96,
            height=30,
            corner_radius=8,
            fg_color=COLOR_BTN_OUTLINE_BG,
            border_width=1,
            border_color=COLOR_BORDER,
            hover_color=COLOR_BTN_OUTLINE_HOVER,
            text_color=COLOR_TEXT_PRIMARY,
            font=ctk.CTkFont(size=11),
            command=self._toggle_batch_box
        )
        self.btn_batch.pack(side="left")

        # Collapsible Batch Box
        self.frame_batch = ctk.CTkFrame(input_card, fg_color="transparent")
        self.txt_batch = ctk.CTkTextbox(
            self.frame_batch, height=80,
            font=ctk.CTkFont(family="Consolas", size=11),
            fg_color=COLOR_BG_INPUT, border_color=COLOR_BORDER, border_width=1,
            text_color=COLOR_TEXT_PRIMARY, corner_radius=8
        )
        self.txt_batch.pack(fill="x", padx=16, pady=(0, 6))

        b_row = ctk.CTkFrame(self.frame_batch, fg_color="transparent")
        b_row.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkButton(b_row, text="➕ Add All to Queue", width=140, height=30, fg_color=COLOR_ACCENT, hover_color=COLOR_ACCENT_HOVER, text_color=COLOR_ACCENT_TEXT, font=ctk.CTkFont(size=11, weight="bold"), command=self._on_batch_add_queue).pack(side="left", padx=(0, 6))
        ctk.CTkButton(b_row, text="▶ Start All Now", width=120, height=30, fg_color=COLOR_BTN_OUTLINE_BG, border_width=1, border_color=COLOR_BORDER, text_color=COLOR_TEXT_PRIMARY, font=ctk.CTkFont(size=11, weight="bold"), command=self._on_batch_start_now).pack(side="left", padx=(0, 6))
        ctk.CTkButton(b_row, text="Close", width=70, height=30, fg_color=COLOR_BTN_OUTLINE_BG, border_width=1, border_color=COLOR_BORDER, text_color=COLOR_TEXT_SECONDARY, font=ctk.CTkFont(size=11), command=self._toggle_batch_box).pack(side="left")

        # ── 3. Queue Section Header & Controls ────────────────────────────────
        queue_header = ctk.CTkFrame(self, fg_color="transparent")
        queue_header.grid(row=2, column=0, sticky="ew", padx=24, pady=(0, 8))
        queue_header.grid_columnconfigure(0, weight=1)

        q_left = ctk.CTkFrame(queue_header, fg_color="transparent")
        q_left.grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            q_left,
            text="Queue",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=COLOR_TEXT_PRIMARY
        ).pack(side="left", padx=(0, 8))

        self.lbl_queue_count = ctk.CTkLabel(
            q_left,
            text="4 items, sample data",
            font=ctk.CTkFont(size=12),
            text_color=COLOR_TEXT_SECONDARY
        )
        self.lbl_queue_count.pack(side="left")

        # Right queue action controls
        q_right = ctk.CTkFrame(queue_header, fg_color="transparent")
        q_right.grid(row=0, column=1, sticky="e")

        self.switch_autostart = ctk.CTkSwitch(
            q_right,
            text="Start automatically",
            font=ctk.CTkFont(size=12),
            text_color=COLOR_TEXT_SECONDARY,
            progress_color=COLOR_ACCENT,
            command=self._on_autostart_change
        )
        if self.config.get("auto_start", True):
            self.switch_autostart.select()
        self.switch_autostart.pack(side="left", padx=(0, 14))

        self.btn_start = ctk.CTkButton(
            q_right,
            text="▶ Start queue",
            width=100,
            height=32,
            corner_radius=8,
            fg_color=COLOR_ACCENT,
            hover_color=COLOR_ACCENT_HOVER,
            text_color=COLOR_ACCENT_TEXT,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._start_queue
        )
        self.btn_start.pack(side="left", padx=(0, 6))

        self.btn_pause = ctk.CTkButton(
            q_right,
            text="⏸ Pause",
            width=76,
            height=32,
            corner_radius=8,
            fg_color=COLOR_BTN_OUTLINE_BG,
            border_width=1,
            border_color=COLOR_BORDER,
            hover_color=COLOR_BTN_OUTLINE_HOVER,
            text_color=COLOR_TEXT_PRIMARY,
            font=ctk.CTkFont(size=12),
            command=self._pause_queue
        )
        self.btn_pause.pack(side="left", padx=(0, 6))

        self.btn_clear = ctk.CTkButton(
            q_right,
            text="🗑 Clear done",
            width=92,
            height=32,
            corner_radius=8,
            fg_color=COLOR_BTN_OUTLINE_BG,
            border_width=1,
            border_color=COLOR_BORDER,
            hover_color=("#FEE2E2", "#3D1A22"),
            text_color=COLOR_STATUS_FAILED_TEXT,
            font=ctk.CTkFont(size=12),
            command=self._clear_completed
        )
        self.btn_clear.pack(side="left")

        # ── 4. Scrollable Queue Cards Container ───────────────────────────────
        self.scroll_frame = ctk.CTkScrollableFrame(
            self,
            fg_color="transparent",
            corner_radius=0
        )
        self.scroll_frame.grid(row=3, column=0, sticky="nsew", padx=24, pady=(0, 8))
        self.scroll_frame.grid_columnconfigure(0, weight=1)

        # Empty placeholder
        self.lbl_empty = ctk.CTkLabel(
            self.scroll_frame,
            text="No items in queue.\nPaste a video or audio link above and click 'Start now' or 'Add to queue'.",
            font=ctk.CTkFont(size=13),
            text_color=COLOR_TEXT_MUTED
        )

        # ── 5. Bottom Status Bar (Saving to D:/Music ...) ──────────────────────
        bottom_bar = ctk.CTkFrame(self, fg_color="transparent", height=36)
        bottom_bar.grid(row=4, column=0, sticky="ew", padx=24, pady=(0, 14))

        ctk.CTkLabel(
            bottom_bar,
            text="📁  Saving to",
            font=ctk.CTkFont(size=12),
            text_color=COLOR_TEXT_SECONDARY
        ).pack(side="left", padx=(0, 4))

        self.lbl_export_dir = ctk.CTkLabel(
            bottom_bar,
            text=self._truncate_path(self.config.get("export_dir")),
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=COLOR_TEXT_PRIMARY,
            cursor="hand2"
        )
        self.lbl_export_dir.pack(side="left", padx=(0, 8))
        self.lbl_export_dir.bind("<Button-1>", lambda e: open_in_folder(self.config.get("export_dir")))

        ctk.CTkButton(
            bottom_bar,
            text="Open",
            width=54,
            height=26,
            corner_radius=6,
            fg_color=COLOR_BTN_OUTLINE_BG,
            border_width=1,
            border_color=COLOR_BORDER,
            hover_color=COLOR_BTN_OUTLINE_HOVER,
            text_color=COLOR_TEXT_PRIMARY,
            font=ctk.CTkFont(size=11),
            command=lambda: open_in_folder(self.config.get("export_dir"))
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            bottom_bar,
            text="Change",
            width=64,
            height=26,
            corner_radius=6,
            fg_color=COLOR_BTN_OUTLINE_BG,
            border_width=1,
            border_color=COLOR_BORDER,
            hover_color=COLOR_BTN_OUTLINE_HOVER,
            text_color=COLOR_TEXT_PRIMARY,
            font=ctk.CTkFont(size=11),
            command=self._pick_export_dir
        ).pack(side="left")

    def _on_header_theme_toggle(self):
        mode = "dark" if self.switch_theme_header.get() else "light"
        app = self.winfo_toplevel()
        if hasattr(app, "set_theme_mode"):
            app.set_theme_mode(mode)

    def _fmt_selected(self) -> str:
        return self.config.get("output_format", "mp3")

    def _select_mp3_preset(self):
        self.config.set("output_format", "mp3")
        self.pill_mp3.configure(fg_color=COLOR_PILL_ACTIVE_BG, text_color=COLOR_PILL_ACTIVE_TEXT)
        self.pill_mp4.configure(fg_color="transparent", text_color=COLOR_PILL_INACTIVE_TEXT)
        self.pill_shorts.configure(fg_color="transparent", text_color=COLOR_PILL_INACTIVE_TEXT)

    def _select_mp4_preset(self):
        self.config.set("output_format", "mp4")
        self.pill_mp4.configure(fg_color=COLOR_PILL_ACTIVE_BG, text_color=COLOR_PILL_ACTIVE_TEXT)
        self.pill_mp3.configure(fg_color="transparent", text_color=COLOR_PILL_INACTIVE_TEXT)
        self.pill_shorts.configure(fg_color="transparent", text_color=COLOR_PILL_INACTIVE_TEXT)

    def _select_shorts_preset(self):
        self.config.set("output_format", "mp4")
        self.pill_shorts.configure(fg_color=COLOR_PILL_ACTIVE_BG, text_color=COLOR_PILL_ACTIVE_TEXT)
        self.pill_mp3.configure(fg_color="transparent", text_color=COLOR_PILL_INACTIVE_TEXT)
        self.pill_mp4.configure(fg_color="transparent", text_color=COLOR_PILL_INACTIVE_TEXT)

    def _toggle_trim(self):
        val = bool(self.switch_trim.get())
        self.config.set("trim_silence", val)

    def _toggle_batch_box(self):
        self._batch_mode_visible = not self._batch_mode_visible
        if self._batch_mode_visible:
            self.frame_batch.grid(row=2, column=0, sticky="ew")
        else:
            self.frame_batch.grid_forget()

    def _on_autostart_change(self):
        val = bool(self.switch_autostart.get())
        self.config.set("auto_start", val)

    def _pick_export_dir(self):
        d = filedialog.askdirectory(title="Choose Export Folder", initialdir=self.config.get("export_dir"))
        if d:
            self.config.set("export_dir", d)
            self.lbl_export_dir.configure(text=self._truncate_path(d))

    def _truncate_path(self, path: str, max_len: int = 32) -> str:
        if not path:
            return ""
        return "…" + path[-(max_len - 1):] if len(path) > max_len else path

    def _paste_clipboard(self):
        try:
            txt = self.clipboard_get().strip()
            if txt:
                self.entry_url.delete(0, "end")
                self.entry_url.insert(0, txt)
        except Exception:
            pass

    def _on_start_now_click(self):
        url = self.entry_url.get().strip()
        if not url:
            return
        items = self.worker.add_items(
            url,
            output_format=self._fmt_selected(),
            export_dir=self.config.get("export_dir"),
            auto_delete=self.config.get("auto_delete_source", True),
            trim_silence=self.config.get("trim_silence", True),
            organize_subfolders=self.config.get("organize_subfolders", False),
            auto_start=False
        )
        if items:
            self.worker.start_item_now(items[0].id)
            self.entry_url.delete(0, "end")
            self._sync_queue_display()

    def _on_add_queue_click(self):
        url = self.entry_url.get().strip()
        if not url:
            return
        items = self.worker.add_items(
            url,
            output_format=self._fmt_selected(),
            export_dir=self.config.get("export_dir"),
            auto_delete=self.config.get("auto_delete_source", True),
            trim_silence=self.config.get("trim_silence", True),
            organize_subfolders=self.config.get("organize_subfolders", False),
            auto_start=self.config.get("auto_start", True)
        )
        if items:
            self.entry_url.delete(0, "end")
            self._sync_queue_display()

    def _add_files(self):
        files = filedialog.askopenfilenames(
            title="Select Audio or Video Files",
            filetypes=[("Media Files", "*.mp3 *.wav *.flac *.m4a *.mp4 *.mkv *.mov *.webm *.ogg *.aac"), ("All Files", "*.*")]
        )
        if files:
            self.worker.add_items(
                list(files),
                output_format=self._fmt_selected(),
                export_dir=self.config.get("export_dir"),
                auto_delete=self.config.get("auto_delete_source", True),
                trim_silence=self.config.get("trim_silence", True),
                organize_subfolders=self.config.get("organize_subfolders", False),
                auto_start=self.config.get("auto_start", True)
            )
            self._sync_queue_display()

    def _on_batch_add_queue(self):
        txt = self.txt_batch.get("1.0", "end").strip()
        if not txt:
            return
        self.worker.add_items(
            txt,
            output_format=self._fmt_selected(),
            export_dir=self.config.get("export_dir"),
            auto_delete=self.config.get("auto_delete_source", True),
            trim_silence=self.config.get("trim_silence", True),
            organize_subfolders=self.config.get("organize_subfolders", False),
            auto_start=self.config.get("auto_start", True)
        )
        self.txt_batch.delete("1.0", "end")
        self._toggle_batch_box()
        self._sync_queue_display()

    def _on_batch_start_now(self):
        txt = self.txt_batch.get("1.0", "end").strip()
        if not txt:
            return
        items = self.worker.add_items(
            txt,
            output_format=self._fmt_selected(),
            export_dir=self.config.get("export_dir"),
            auto_delete=self.config.get("auto_delete_source", True),
            trim_silence=self.config.get("trim_silence", True),
            organize_subfolders=self.config.get("organize_subfolders", False),
            auto_start=False
        )
        if items:
            self.worker.start_item_now(items[0].id)
        self.txt_batch.delete("1.0", "end")
        self._toggle_batch_box()
        self._sync_queue_display()

    def _start_queue(self):
        self.worker.start_queue()

    def _pause_queue(self):
        self.worker.pause_queue()

    def _clear_completed(self):
        self.worker.clear_completed()
        self._sync_queue_display()

    def _sync_queue_display(self):
        q = self.worker.get_queue_items()
        count = len(q)
        if count == 4 and any(i.id == "sample-1" for i in q):
            self.lbl_queue_count.configure(text="4 items, sample data")
        else:
            self.lbl_queue_count.configure(text=f"{count} items" if count != 1 else "1 item")

        # Update root app sidebar badge
        app = self.winfo_toplevel()
        if hasattr(app, "update_nav_badge"):
            app.update_nav_badge(count)

        if not q:
            self.lbl_empty.pack(pady=40)
            for w in self._row_widgets.values():
                w.destroy()
            self._row_widgets.clear()
            return

        self.lbl_empty.pack_forget()

        current_ids = {i.id for i in q}
        for item_id in list(self._row_widgets.keys()):
            if item_id not in current_ids:
                self._row_widgets[item_id].destroy()
                del self._row_widgets[item_id]

        for idx, item in enumerate(q):
            if item.id in self._row_widgets:
                self._row_widgets[item.id].refresh(item)
                self._row_widgets[item.id].pack_configure(pady=(0, 8), fill="x")
            else:
                row = QueueRowWidget(
                    self.scroll_frame,
                    item=item,
                    on_cancel_cb=self.worker.cancel_item,
                    on_start_now_cb=self.worker.start_item_now,
                    on_retry_cb=self.worker.retry_item,
                    on_remove_cb=self._on_remove_item,
                    on_move_up_cb=self.worker.move_item_up,
                    on_move_down_cb=self.worker.move_item_down
                )
                row.pack(pady=(0, 8), fill="x")
                self._row_widgets[item.id] = row

    def _on_remove_item(self, item_id: str):
        self.worker.remove_item(item_id)
        self._sync_queue_display()

    def _poll_events(self):
        try:
            while not self.event_q.empty():
                evt = self.event_q.get_nowait()
                ev_type = evt.get("event")
                item = evt.get("item")

                if ev_type in ("ITEMS_ADDED", "QUEUE_STARTED", "QUEUE_PAUSED", "QUEUE_IDLE"):
                    self._sync_queue_display()

                elif ev_type in ("ITEM_STARTED", "ITEM_COMPLETED", "ITEM_FAILED", "ITEM_CANCELLED"):
                    if item and item.id in self._row_widgets:
                        self._row_widgets[item.id].refresh(item)
                    self._sync_queue_display()

                    if ev_type == "ITEM_COMPLETED" and self.config.get("sound_notifications", True):
                        try:
                            import winsound
                            winsound.MessageBeep(winsound.MB_ICONASTERISK)
                        except Exception:
                            pass

                elif ev_type == "ITEM_PROGRESS":
                    if item and item.id in self._row_widgets:
                        self._row_widgets[item.id].refresh(item)

        except Exception as e:
            logger.debug(f"Event poll error: {e}")
        finally:
            self.after(80, self._poll_events)


# ═══════════════════════════════════════════════════════════════════════════════
#  HistoryTab (Library)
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
        toolbar = ctk.CTkFrame(self, fg_color="transparent", height=48)
        toolbar.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 10))
        toolbar.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            toolbar, text="Conversion Library",
            font=ctk.CTkFont(size=22, weight="bold"), text_color=COLOR_TEXT_PRIMARY, anchor="w"
        ).grid(row=0, column=0, sticky="w")

        btn_box = ctk.CTkFrame(toolbar, fg_color="transparent")
        btn_box.grid(row=0, column=1, sticky="e")

        ctk.CTkButton(
            btn_box, text="🔄 Refresh", width=85, height=32, corner_radius=8,
            fg_color=COLOR_BTN_OUTLINE_BG, border_width=1, border_color=COLOR_BORDER,
            hover_color=COLOR_BTN_OUTLINE_HOVER, text_color=COLOR_TEXT_PRIMARY, font=ctk.CTkFont(size=11),
            command=self.refresh
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            btn_box, text="🗑 Clear History", width=105, height=32, corner_radius=8,
            fg_color=COLOR_BTN_OUTLINE_BG, border_width=1, border_color=COLOR_BORDER,
            hover_color=("#FEE2E2", "#3D1A22"), text_color=COLOR_STATUS_FAILED_TEXT, font=ctk.CTkFont(size=11),
            command=self._clear_all
        ).pack(side="left")

        # Scroll frame
        self.scroll_frame = ctk.CTkScrollableFrame(self, fg_color="transparent", corner_radius=0)
        self.scroll_frame.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 14))
        self.scroll_frame.grid_columnconfigure(0, weight=1)

    def refresh(self):
        for w in self.scroll_frame.winfo_children():
            w.destroy()

        records = self.db.get_all_records()
        if not records:
            ctk.CTkLabel(
                self.scroll_frame,
                text="No conversion history yet.\nCompleted vocal extractions will appear here.",
                font=ctk.CTkFont(size=13), text_color=COLOR_TEXT_MUTED
            ).pack(pady=40)
            return

        for rec in records:
            card = ctk.CTkFrame(self.scroll_frame, fg_color=COLOR_BG_CARD, corner_radius=12, border_width=1, border_color=COLOR_BORDER)
            card.pack(fill="x", pady=(0, 8), padx=2)
            card.grid_columnconfigure(1, weight=1)

            ctk.CTkLabel(card, text="🎵" if rec.get("output_format", "mp3") == "mp3" else "🎬", font=ctk.CTkFont(size=20), width=36).grid(row=0, column=0, rowspan=2, padx=(14, 8), pady=10)

            title = rec.get("title", "Untitled")[:65]
            ctk.CTkLabel(card, text=title, font=ctk.CTkFont(size=13, weight="bold"), text_color=COLOR_TEXT_PRIMARY, anchor="w").grid(row=0, column=1, sticky="w", pady=(8, 0))

            dur = fmt_duration(rec.get("duration_sec", 0))
            sz = fmt_size(rec.get("file_size_bytes", 0))
            ts = rec.get("created_at", "")[:16]
            ctk.CTkLabel(card, text=f"{rec.get('output_format', 'MP3').upper()} · {dur} · {sz} · {ts}", font=ctk.CTkFont(size=11), text_color=COLOR_TEXT_SECONDARY, anchor="w").grid(row=1, column=1, sticky="w", pady=(0, 8))

            out_p = rec.get("output_path", "")
            btn_box = ctk.CTkFrame(card, fg_color="transparent")
            btn_box.grid(row=0, column=2, rowspan=2, padx=12, pady=10)

            if out_p and os.path.exists(out_p):
                ctk.CTkButton(btn_box, text="▶ Play", width=62, height=28, corner_radius=6, fg_color=COLOR_ACCENT, hover_color=COLOR_ACCENT_HOVER, text_color=COLOR_ACCENT_TEXT, font=ctk.CTkFont(size=11, weight="bold"), command=lambda p=out_p: play_file(p)).pack(side="left", padx=2)
                ctk.CTkButton(btn_box, text="📁", width=30, height=28, corner_radius=6, fg_color=COLOR_BTN_OUTLINE_BG, border_width=1, border_color=COLOR_BORDER, hover_color=COLOR_BTN_OUTLINE_HOVER, text_color=COLOR_TEXT_PRIMARY, font=ctk.CTkFont(size=11), command=lambda p=out_p: open_in_folder(p)).pack(side="left", padx=2)
            else:
                ctk.CTkLabel(btn_box, text="(file removed)", font=ctk.CTkFont(size=10), text_color=COLOR_TEXT_MUTED).pack(side="left", padx=4)

    def _clear_all(self):
        if messagebox.askyesno("Clear History", "Are you sure you want to delete all conversion history?"):
            self.db.clear_history()
            self.refresh()


# ═══════════════════════════════════════════════════════════════════════════════
#  SettingsTab
# ═══════════════════════════════════════════════════════════════════════════════
class SettingsTab(ctk.CTkScrollableFrame):
    def __init__(self, master, config: ConfigManager, **kwargs):
        super().__init__(master, fg_color="transparent", corner_radius=0, **kwargs)
        self.config = config
        self._build()

    def _build(self):
        self.grid_columnconfigure(0, weight=1)

        lbl_h = ctk.CTkLabel(self, text="Application Settings", font=ctk.CTkFont(size=22, weight="bold"), text_color=COLOR_TEXT_PRIMARY, anchor="w")
        lbl_h.grid(row=0, column=0, sticky="w", padx=24, pady=(20, 14))

        # 1. Appearance / Theme
        card_theme = self._make_card("🎨  Appearance & Theme", row=1)
        self.seg_theme = ctk.CTkSegmentedButton(
            card_theme,
            values=["Light (Royal Blue)", "Dark (Warm Gold)", "System Default"],
            font=ctk.CTkFont(size=12),
            selected_color=COLOR_ACCENT,
            text_color=COLOR_TEXT_PRIMARY,
            command=self._on_theme_change
        )
        cur_theme = self.config.get("appearance_mode", "dark")
        if cur_theme == "light":
            self.seg_theme.set("Light (Royal Blue)")
        elif cur_theme == "system":
            self.seg_theme.set("System Default")
        else:
            self.seg_theme.set("Dark (Warm Gold)")
        self.seg_theme.grid(row=0, column=0, sticky="w", padx=16, pady=(8, 14))

        # 2. Export Folder
        card1 = self._make_card("📁  Default Export Folder", row=2)
        card1.grid_columnconfigure(0, weight=1)
        self.lbl_dir = ctk.CTkLabel(card1, text=self.config.get("export_dir"), font=ctk.CTkFont(size=12), text_color=COLOR_TEXT_PRIMARY, anchor="w")
        self.lbl_dir.grid(row=0, column=0, sticky="w", padx=16, pady=(8, 12))
        ctk.CTkButton(card1, text="Open Folder", width=100, height=30, corner_radius=6, fg_color=COLOR_BTN_OUTLINE_BG, border_width=1, border_color=COLOR_BORDER, hover_color=COLOR_BTN_OUTLINE_HOVER, text_color=COLOR_TEXT_PRIMARY, font=ctk.CTkFont(size=11), command=lambda: open_in_folder(self.config.get("export_dir"))).grid(row=0, column=1, padx=(0, 6), pady=(8, 12))
        ctk.CTkButton(card1, text="Change Folder", width=106, height=30, corner_radius=6, fg_color=COLOR_ACCENT, hover_color=COLOR_ACCENT_HOVER, text_color=COLOR_ACCENT_TEXT, font=ctk.CTkFont(size=11, weight="bold"), command=self._pick_dir).grid(row=0, column=2, padx=(0, 16), pady=(8, 12))

        # 3. Default Format
        card2 = self._make_card("🎵  Default Output Format", row=3)
        self.seg_fmt = ctk.CTkSegmentedButton(card2, values=["Audio (MP3)", "Video (MP4)"], font=ctk.CTkFont(size=12), selected_color=COLOR_ACCENT, text_color=COLOR_TEXT_PRIMARY, command=self._on_fmt_change)
        fmt = self.config.get("output_format", "mp3")
        self.seg_fmt.set("Audio (MP3)" if fmt == "mp3" else "Video (MP4)")
        self.seg_fmt.grid(row=0, column=0, sticky="w", padx=16, pady=(8, 14))

        # 4. Smart Music Gap Trimming
        card3 = self._make_card("✂️  Smart Music Gap Trimmer (Dead-Air Auto-Cutter)", row=4)
        self.chk_trim = ctk.CTkCheckBox(card3, text="Automatically detect & compress long instrumental silences down to 1.5s natural pauses", font=ctk.CTkFont(size=12), text_color=COLOR_TEXT_PRIMARY, fg_color=COLOR_ACCENT, hover_color=COLOR_ACCENT_HOVER, border_color=COLOR_BORDER, command=self._on_trim_change)
        if self.config.get("trim_silence", True):
            self.chk_trim.select()
        self.chk_trim.grid(row=0, column=0, sticky="w", padx=16, pady=(8, 14))

        # 5. Auto-delete Source
        card4 = self._make_card("🗑  Auto-Delete Source Media", row=5)
        self.chk_autodel = ctk.CTkCheckBox(card4, text="Delete downloaded / source file after successful vocal extraction (zero clutter)", font=ctk.CTkFont(size=12), text_color=COLOR_TEXT_PRIMARY, fg_color=COLOR_ACCENT, hover_color=COLOR_ACCENT_HOVER, border_color=COLOR_BORDER, command=self._on_autodel_change)
        if self.config.get("auto_delete_source", True):
            self.chk_autodel.select()
        self.chk_autodel.grid(row=0, column=0, sticky="w", padx=16, pady=(8, 14))

        # 6. Format Subfolders
        card5 = self._make_card("📁  Format Subfolder Organization", row=6)
        self.chk_subfolders = ctk.CTkCheckBox(card5, text="Automatically organize exports into dedicated 'Vocals_Audio/' and 'Vocals_Video/' subfolders", font=ctk.CTkFont(size=12), text_color=COLOR_TEXT_PRIMARY, fg_color=COLOR_ACCENT, hover_color=COLOR_ACCENT_HOVER, border_color=COLOR_BORDER, command=self._on_subfolder_change)
        if self.config.get("organize_subfolders", False):
            self.chk_subfolders.select()
        self.chk_subfolders.grid(row=0, column=0, sticky="w", padx=16, pady=(8, 14))

        # 7. Completion Chime
        card6 = self._make_card("🔔  Completion Chime & Sound Alerts", row=7)
        self.chk_sound = ctk.CTkCheckBox(card6, text="Play gentle system chime when queue conversions complete", font=ctk.CTkFont(size=12), text_color=COLOR_TEXT_PRIMARY, fg_color=COLOR_ACCENT, hover_color=COLOR_ACCENT_HOVER, border_color=COLOR_BORDER, command=self._on_sound_change)
        if self.config.get("sound_notifications", True):
            self.chk_sound.select()
        self.chk_sound.grid(row=0, column=0, sticky="w", padx=16, pady=(8, 14))

        # 8. Hardware stats
        card7 = self._make_card("🔧  Active Hardware Throttling (Protected Mode)", row=8)
        hw_text = (
            "• CPU threads capped: 2 (2 cores reserved for Windows & Browser)\n"
            "• Process priority: BELOW_NORMAL_PRIORITY_CLASS (zero stutter)\n"
            "• Sequential FIFO queue: 1 track at a time (zero RAM spike)\n"
            "• Temp directory: automatically purged to 0 bytes when idle\n"
            "• RAM: gc.collect() + WAV buffer purge after each item\n"
            "• Deduplication: active (duplicate links rejected automatically)"
        )
        ctk.CTkLabel(card7, text=hw_text, font=ctk.CTkFont(family="Consolas", size=11), text_color=COLOR_TEXT_SECONDARY, justify="left", anchor="w").grid(row=0, column=0, sticky="w", padx=16, pady=(8, 14))

        # 9. About
        card8 = self._make_card("ℹ️  About PureVoice Studio Pro", row=9)
        about_text = (
            f"{APP_NAME}  v{APP_VERSION}\n"
            "Local AI Vocal Isolation & Smart Music Trimmer.\n"
            "Model: UVR-MDX-NET-Voc_FT (ONNX)  •  Runs 100% offline\n"
            "Built for Abdaal's Islamic YouTube Channel — Qawwalis, Naats, Ghazals"
        )
        ctk.CTkLabel(card8, text=about_text, font=ctk.CTkFont(size=12), text_color=COLOR_TEXT_SECONDARY, justify="left", anchor="w").grid(row=0, column=0, sticky="w", padx=16, pady=(8, 14))

    def _make_card(self, title: str, row: int) -> ctk.CTkFrame:
        wrapper = ctk.CTkFrame(self, fg_color="transparent")
        wrapper.grid(row=row, column=0, sticky="ew", padx=24, pady=(0, 12))
        wrapper.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(wrapper, text=title, font=ctk.CTkFont(size=13, weight="bold"), text_color=COLOR_TEXT_PRIMARY, anchor="w").grid(row=0, column=0, sticky="w", pady=(0, 4))
        card = ctk.CTkFrame(wrapper, fg_color=COLOR_BG_CARD, corner_radius=12, border_width=1, border_color=COLOR_BORDER)
        card.grid(row=1, column=0, sticky="ew")
        card.grid_columnconfigure(0, weight=1)
        return card

    def _on_theme_change(self, value):
        if "Light" in value:
            mode = "light"
        elif "System" in value:
            mode = "system"
        else:
            mode = "dark"
        app = self.winfo_toplevel()
        if hasattr(app, "set_theme_mode"):
            app.set_theme_mode(mode)

    def _pick_dir(self):
        d = filedialog.askdirectory(title="Choose Export Folder", initialdir=self.config.get("export_dir"))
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
#  PureVoiceApp — Application Shell with Left Sidebar & Dual Theme Toggle
# ═══════════════════════════════════════════════════════════════════════════════
class PureVoiceApp(ctk.CTk):
    def __init__(self):
        self.config_mgr = ConfigManager()
        mode = self.config_mgr.get("appearance_mode", "dark")
        ctk.set_appearance_mode(mode)
        ctk.set_default_color_theme("dark-blue")

        super().__init__()

        self.title("PureVoice Studio Pro • Pull the vocals out of any link")
        self._setup_window()
        self._setup_backend()
        self._build_ui()

    def _setup_window(self):
        geom = self.config_mgr.get("window_geometry", "1140x780")
        self.geometry(geom)
        self.minsize(960, 640)

        # Center on screen
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        try:
            ww, wh = map(int, geom.split("x"))
        except Exception:
            ww, wh = 1140, 780
        x = max(0, (sw - ww) // 2)
        y = max(0, (sh - wh) // 2)
        self.geometry(f"{ww}x{wh}+{x}+{y}")

        self.configure(fg_color=COLOR_BG_ROOT)

        # Set taskbar identity and icons
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("purevoice.studio.pro.v2")
            except Exception:
                pass

        try:
            if ICON_ICO.exists():
                self.iconbitmap(default=str(ICON_ICO))
        except Exception as e:
            logger.debug(f"Could not set iconbitmap: {e}")

        try:
            icon_source = ICON_PNG_256 if ICON_PNG_256.exists() else ICON_PNG
            if icon_source.exists() and PIL_AVAILABLE:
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
        self.grid_columnconfigure(0, weight=0) # Sidebar
        self.grid_columnconfigure(1, weight=1) # Main View
        self.grid_rowconfigure(0, weight=1)

        # ── 1. Left Sidebar ───────────────────────────────────────────────────
        self.sidebar = ctk.CTkFrame(
            self,
            width=220,
            corner_radius=0,
            fg_color=COLOR_BG_SIDEBAR,
            border_width=0
        )
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)
        self.sidebar.grid_columnconfigure(0, weight=1)
        self.sidebar.grid_rowconfigure(3, weight=1)

        # Brand Tile Header
        brand_frame = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        brand_frame.grid(row=0, column=0, sticky="ew", padx=16, pady=(20, 12))

        # Brand Icon Frame
        self.icon_box = ctk.CTkFrame(brand_frame, width=38, height=38, corner_radius=10, fg_color="transparent")
        self.icon_box.pack(side="left", padx=(0, 10))
        self.icon_box.pack_propagate(False)

        try:
            if BRAND_TILE_LIGHT.exists() and BRAND_TILE_DARK.exists() and PIL_AVAILABLE:
                img_l = Image.open(str(BRAND_TILE_LIGHT)).convert("RGBA")
                img_d = Image.open(str(BRAND_TILE_DARK)).convert("RGBA")
                self._brand_img = ctk.CTkImage(light_image=img_l, dark_image=img_d, size=(38, 38))
                lbl_tile = ctk.CTkLabel(self.icon_box, image=self._brand_img, text="")
                lbl_tile.pack(expand=True)
            elif ICON_PNG_256.exists() and PIL_AVAILABLE:
                p_img = Image.open(str(ICON_PNG_256)).convert("RGBA").resize((32, 32), Image.Resampling.LANCZOS)
                self._brand_img = ctk.CTkImage(light_image=p_img, dark_image=p_img, size=(32, 32))
                lbl_tile = ctk.CTkLabel(self.icon_box, image=self._brand_img, text="")
                lbl_tile.pack(expand=True)
            else:
                ctk.CTkLabel(self.icon_box, text="🎙", font=ctk.CTkFont(size=20)).pack(expand=True)
        except Exception:
            ctk.CTkLabel(self.icon_box, text="🎙", font=ctk.CTkFont(size=20)).pack(expand=True)

        # Brand Text
        brand_text_box = ctk.CTkFrame(brand_frame, fg_color="transparent")
        brand_text_box.pack(side="left", fill="both", expand=True)

        ctk.CTkLabel(
            brand_text_box,
            text="PureVoice",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=COLOR_TEXT_PRIMARY,
            anchor="w"
        ).pack(anchor="w")

        ctk.CTkLabel(
            brand_text_box,
            text="Studio Pro",
            font=ctk.CTkFont(size=11),
            text_color=COLOR_TEXT_SECONDARY,
            anchor="w"
        ).pack(anchor="w")

        # ── Dedicated Sidebar Theme Toggle ("dogle button") ───────────────────
        toggle_frame = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        toggle_frame.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 16))
        toggle_frame.grid_columnconfigure(0, weight=1)

        cur_mode = self.config_mgr.get("appearance_mode", "dark")
        self.seg_theme_sidebar = ctk.CTkSegmentedButton(
            toggle_frame,
            values=["☀️ Light", "🌙 Dark"],
            font=ctk.CTkFont(size=11, weight="bold"),
            selected_color=COLOR_ACCENT,
            selected_hover_color=COLOR_ACCENT_HOVER,
            command=self._on_sidebar_theme_toggle,
            height=30
        )
        self.seg_theme_sidebar.set("🌙 Dark" if cur_mode == "dark" else "☀️ Light")
        self.seg_theme_sidebar.grid(row=0, column=0, sticky="ew")

        # Nav Buttons Container
        nav_frame = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        nav_frame.grid(row=2, column=0, sticky="ew", padx=12)
        nav_frame.grid_columnconfigure(0, weight=1)

        # 1. Queue Nav Button
        self.btn_nav_queue = ctk.CTkButton(
            nav_frame,
            text="  ≡   Queue",
            height=40,
            corner_radius=8,
            anchor="w",
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color=COLOR_NAV_ACTIVE_BG,
            hover_color=COLOR_BG_CARD_HOVER,
            text_color=COLOR_TEXT_PRIMARY,
            command=lambda: self._switch_tab("queue")
        )
        self.btn_nav_queue.grid(row=0, column=0, sticky="ew", pady=(0, 6))

        # Dynamic Badge Pill inside Queue Nav Button
        self.badge_queue = ctk.CTkFrame(
            self.btn_nav_queue,
            width=22,
            height=22,
            corner_radius=11,
            fg_color=COLOR_ACCENT
        )
        self.badge_queue.place(relx=0.92, rely=0.5, anchor="center")
        self.badge_queue.pack_propagate(False)

        self.lbl_badge_num = ctk.CTkLabel(
            self.badge_queue,
            text="4",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=COLOR_ACCENT_TEXT
        )
        self.lbl_badge_num.pack(expand=True)

        # 2. Library Nav Button
        self.btn_nav_library = ctk.CTkButton(
            nav_frame,
            text="  | |\  Library",
            height=40,
            corner_radius=8,
            anchor="w",
            font=ctk.CTkFont(size=13),
            fg_color="transparent",
            hover_color=COLOR_BG_CARD_HOVER,
            text_color=COLOR_TEXT_SECONDARY,
            command=lambda: self._switch_tab("library")
        )
        self.btn_nav_library.grid(row=1, column=0, sticky="ew", pady=(0, 6))

        # 3. Settings Nav Button
        self.btn_nav_settings = ctk.CTkButton(
            nav_frame,
            text="  ⚙   Settings",
            height=40,
            corner_radius=8,
            anchor="w",
            font=ctk.CTkFont(size=13),
            fg_color="transparent",
            hover_color=COLOR_BG_CARD_HOVER,
            text_color=COLOR_TEXT_SECONDARY,
            command=lambda: self._switch_tab("settings")
        )
        self.btn_nav_settings.grid(row=2, column=0, sticky="ew")

        # Bottom Ready Card
        ready_card = ctk.CTkFrame(
            self.sidebar,
            fg_color=COLOR_BG_CARD,
            corner_radius=12,
            border_width=1,
            border_color=COLOR_BORDER
        )
        ready_card.grid(row=4, column=0, sticky="sew", padx=14, pady=16)

        ready_header = ctk.CTkFrame(ready_card, fg_color="transparent")
        ready_header.pack(fill="x", padx=12, pady=(10, 4))

        ctk.CTkLabel(
            ready_header,
            text="● Ready",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=("#10B981", "#34D399")
        ).pack(side="left")

        ctk.CTkLabel(
            ready_card,
            text="Runs offline on your processor. No graphics card needed.",
            font=ctk.CTkFont(size=10),
            text_color=COLOR_TEXT_SECONDARY,
            justify="left",
            wraplength=170
        ).pack(fill="x", padx=12, pady=(0, 10))

        # ── 2. Main Content Views Container ───────────────────────────────────
        self.main_container = ctk.CTkFrame(self, fg_color=COLOR_BG_ROOT, corner_radius=0)
        self.main_container.grid(row=0, column=1, sticky="nsew")
        self.main_container.grid_columnconfigure(0, weight=1)
        self.main_container.grid_rowconfigure(0, weight=1)

        # Create Views
        self.queue_tab = QueueTab(
            self.main_container,
            worker=self.worker,
            config=self.config_mgr,
            event_q=self.event_q
        )
        self.history_tab = HistoryTab(
            self.main_container,
            db=self.history_db
        )
        self.settings_tab = SettingsTab(
            self.main_container,
            config=self.config_mgr
        )

        # Tabview compatibility mock
        class _TabviewMock:
            def __init__(self, parent_app):
                self.app = parent_app
            def set(self, tab_name):
                if "queue" in tab_name.lower():
                    self.app._switch_tab("queue")
                elif "library" in tab_name.lower():
                    self.app._switch_tab("library")
                elif "settings" in tab_name.lower():
                    self.app._switch_tab("settings")
            def get(self):
                return self.app._active_tab

        self.tabview = _TabviewMock(self)
        self._active_tab = "queue"
        self._switch_tab("queue")

    def _on_sidebar_theme_toggle(self, value: str):
        mode = "light" if "Light" in value else "dark"
        self.set_theme_mode(mode)

    def set_theme_mode(self, mode: str):
        self.config_mgr.set("appearance_mode", mode)
        ctk.set_appearance_mode(mode)

        # Sync sidebar toggle
        if hasattr(self, "seg_theme_sidebar"):
            self.seg_theme_sidebar.set("🌙 Dark" if mode == "dark" else "☀️ Light")

        # Sync header switch
        if hasattr(self, "queue_tab") and hasattr(self.queue_tab, "switch_theme_header"):
            if mode == "dark":
                self.queue_tab.switch_theme_header.select()
            else:
                self.queue_tab.switch_theme_header.deselect()

        # Sync settings tab if exists
        if hasattr(self, "settings_tab") and hasattr(self.settings_tab, "seg_theme"):
            if mode == "light":
                self.settings_tab.seg_theme.set("Light (Royal Blue)")
            elif mode == "system":
                self.settings_tab.seg_theme.set("System Default")
            else:
                self.settings_tab.seg_theme.set("Dark (Warm Gold)")

    def _switch_tab(self, tab_name: str):
        self._active_tab = tab_name
        self.queue_tab.grid_forget()
        self.history_tab.grid_forget()
        self.settings_tab.grid_forget()

        # Update button highlights
        self.btn_nav_queue.configure(
            fg_color=COLOR_NAV_ACTIVE_BG if tab_name == "queue" else "transparent",
            text_color=COLOR_TEXT_PRIMARY if tab_name == "queue" else COLOR_TEXT_SECONDARY
        )
        self.btn_nav_library.configure(
            fg_color=COLOR_NAV_ACTIVE_BG if tab_name == "library" else "transparent",
            text_color=COLOR_TEXT_PRIMARY if tab_name == "library" else COLOR_TEXT_SECONDARY
        )
        self.btn_nav_settings.configure(
            fg_color=COLOR_NAV_ACTIVE_BG if tab_name == "settings" else "transparent",
            text_color=COLOR_TEXT_PRIMARY if tab_name == "settings" else COLOR_TEXT_SECONDARY
        )

        if tab_name == "queue":
            self.queue_tab.grid(row=0, column=0, sticky="nsew")
        elif tab_name == "library":
            self.history_tab.refresh()
            self.history_tab.grid(row=0, column=0, sticky="nsew")
        elif tab_name == "settings":
            self.settings_tab.grid(row=0, column=0, sticky="nsew")

    def update_nav_badge(self, count: int):
        self.lbl_badge_num.configure(text=str(count))


def main():
    app = PureVoiceApp()
    app.mainloop()

if __name__ == "__main__":
    main()
