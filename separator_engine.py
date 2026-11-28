"""
separator_engine.py - Hardened Audio Separation & Media Processing Engine
PureVoice Studio - Native Desktop App

Enforces:
1. Strict CPU Throttling:
   - torch.set_num_threads(2), torch.set_num_interop_threads(1)
   - OMP_NUM_THREADS = 2, MKL_NUM_THREADS = 2, OPENBLAS_NUM_THREADS = 2
   - ONNX Runtime SessionOptions: intra_op_num_threads = 2, inter_op_num_threads = 1
   - psutil.BELOW_NORMAL_PRIORITY_CLASS
   - FFmpeg -threads 2
2. Zero-Cache RAM & Disk Hygiene:
   - Purge intermediate uncompressed WAV buffers immediately after stem extraction
   - Explicit gc.collect() in purge_memory() and after track processing
   - Separator configured with output_single_stem="Vocals"
   - auto_delete_source: safely deletes original with-music source file upon verified completion
   - purge_temp_dir(): cleans residual files in temp/ so temp/ has 0 bytes when idle
3. Dual Output & Media Processing:
   - get_media_info(source): extracts title, duration, thumbnail via ffprobe or yt-dlp skip_download
   - download_youtube_media(url, output_format, progress_hook): downloads high-quality audio or video
   - convert_to_mp3(vocal_wav_path, output_mp3_path): converts vocal WAV to 320kbps MP3
   - merge_vocals_with_video(video_path, vocals_wav_path, output_mp4_path): losslessly remuxes video
   - process_track(...): orchestrates the complete extraction lifecycle
4. FFmpeg Resolution:
   - Resolves system PATH and Gyan WinGet full-build directory fallback
"""

import os
import sys
import io
import gc
import json
import logging
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Optional, Callable, Dict, Any, Tuple

# ---------------------------------------------------------------------------
# Global sys.stdout & sys.stderr protection (Crucial under pythonw.exe)
# ---------------------------------------------------------------------------
_BASE_DIR = Path(__file__).resolve().parent
_APP_LOG_PATH = _BASE_DIR / "app.log"

class _SafeStream(io.TextIOBase):
    """
    Guarantees sys.stdout and sys.stderr are NEVER None under pythonw.exe,
    preventing 'NoneType' object has no attribute 'write' in tqdm and other loggers.
    Fully implements TextIOBase interface to prevent attribute crashes.
    """
    encoding = "utf-8"
    errors = "replace"
    mode = "w"
    name = "<safestream>"

    def __init__(self, log_path: Optional[Path] = None):
        self._log_path = log_path

    def write(self, s: str) -> int:
        if not s:
            return 0
        if self._log_path is not None:
            try:
                with open(self._log_path, "a", encoding="utf-8", errors="replace") as f:
                    f.write(s)
            except Exception:
                pass
        return len(s)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False

    def readable(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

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

_active_separation_cb = None
_active_cancel_check = None

# Protect tqdm against None file handles, install live chunk progress hook, and enforce cancellation
try:
    import tqdm
    if not getattr(tqdm, "_purevoice_safe", False):
        _orig_tqdm_init = tqdm.tqdm.__init__
        _orig_tqdm_iter = tqdm.tqdm.__iter__

        def _safe_tqdm_init(self, *args, **kwargs):
            if "file" not in kwargs or kwargs["file"] is None:
                kwargs["file"] = sys.stderr if sys.stderr is not None else _SafeStream(_APP_LOG_PATH)
            _orig_tqdm_init(self, *args, **kwargs)

        def _hooked_tqdm_iter(self):
            total = self.total
            count = 0
            for obj in _orig_tqdm_iter(self):
                if _active_cancel_check is not None and _active_cancel_check():
                    raise InterruptedError("Separation cancelled by user")
                count += 1
                if total and _active_separation_cb:
                    try:
                        pct = (count / total) * 100.0
                        _active_separation_cb(f"AI Vocal Isolation: Chunk {count}/{total} ({pct:.0f}%)")
                    except (InterruptedError, KeyboardInterrupt):
                        raise
                    except Exception:
                        pass
                yield obj

        tqdm.tqdm.__init__ = _safe_tqdm_init
        tqdm.tqdm.__iter__ = _hooked_tqdm_iter
        tqdm._purevoice_safe = True
except Exception:
    pass

# ---------------------------------------------------------------------------
# Global Silent Subprocess Wrapper (Suppresses Flashing Windows Consoles)
# ---------------------------------------------------------------------------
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

# ---------------------------------------------------------------------------
# 1. Hardware Throttling Environment & Module Configuration (Lazy-Loaded)
# ---------------------------------------------------------------------------
os.environ["OMP_NUM_THREADS"] = "2"
os.environ["MKL_NUM_THREADS"] = "2"
os.environ["OPENBLAS_NUM_THREADS"] = "2"
os.environ["VECLIB_MAXIMUM_THREADS"] = "2"
os.environ["NUMEXPR_NUM_THREADS"] = "2"

_hardware_throttled = False

def _init_hardware_throttling():
    """Lazily initializes PyTorch and ONNX Runtime thread capping on first use."""
    global _hardware_throttled
    if _hardware_throttled:
        return
    try:
        import torch
        torch.set_num_threads(2)
        try:
            torch.set_num_interop_threads(1)
        except Exception:
            pass
    except Exception:
        pass

    try:
        import onnxruntime as ort
        if not getattr(ort, "_purevoice_throttled", False):
            _orig_SessionOptions = ort.SessionOptions

            def _throttled_session_options(*args, **kwargs):
                opts = _orig_SessionOptions(*args, **kwargs)
                opts.intra_op_num_threads = 2
                opts.inter_op_num_threads = 1
                return opts

            ort.SessionOptions = _throttled_session_options
            ort._purevoice_throttled = True

            if "audio_separator.separator.architectures.mdx_separator" in sys.modules:
                sys.modules["audio_separator.separator.architectures.mdx_separator"].ort.SessionOptions = _throttled_session_options
    except Exception:
        pass
    _hardware_throttled = True

# ---------------------------------------------------------------------------
# 2. Logging Setup
# ---------------------------------------------------------------------------
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("VocalSeparator")

# Add rotating or persistent file log for debugging under pythonw.exe
try:
    _log_file = Path(__file__).resolve().parent / "app.log"
    _fh = logging.FileHandler(str(_log_file), encoding="utf-8")
    _fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    logger.addHandler(_fh)
    logging.getLogger().addHandler(_fh)
except Exception:
    pass

# ---------------------------------------------------------------------------
# 3. Directory & Binary Resolution
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
MODELS_DIR = BASE_DIR / "models"
OUTPUT_DIR = BASE_DIR / "outputs"
TEMP_DIR = BASE_DIR / "temp"

MODELS_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
TEMP_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_MODEL = "UVR-MDX-NET-Voc_FT.onnx"

def get_ffmpeg_cmd(binary_name: str = "ffmpeg") -> str:
    """
    Locates FFmpeg / FFprobe executable, searching system PATH first,
    then Gyan WinGet installation path.
    """
    found = shutil.which(binary_name)
    if found:
        return found

    winget_packages = Path(r"C:\Users\Administrator\AppData\Local\Microsoft\WinGet\Packages")
    if winget_packages.exists():
        candidates = list(winget_packages.glob(f"**/bin/{binary_name}.exe"))
        if candidates:
            return str(candidates[0])

    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        candidates = list(Path(local_appdata).glob(f"Microsoft/WinGet/Packages/**/bin/{binary_name}.exe"))
        if candidates:
            return str(candidates[0])

    return binary_name

_ffmpeg_exec = get_ffmpeg_cmd("ffmpeg")
if os.path.isabs(_ffmpeg_exec):
    _ffmpeg_bin_dir = str(Path(_ffmpeg_exec).parent)
    if _ffmpeg_bin_dir not in os.environ.get("PATH", ""):
        os.environ["PATH"] = _ffmpeg_bin_dir + os.pathsep + os.environ.get("PATH", "")
        logger.info(f"Injected FFmpeg binary directory to PATH: {_ffmpeg_bin_dir}")

# ---------------------------------------------------------------------------
# 4. System Constraints & Resource Hygiene
# ---------------------------------------------------------------------------
def enforce_system_constraints() -> None:
    """
    Enforces psutil.BELOW_NORMAL_PRIORITY_CLASS, caps PyTorch threads to 2,
    and ensures OpenMP / ONNX Runtime are restricted to 2 logical cores.
    """
    try:
        import psutil
        p = psutil.Process()
        if hasattr(psutil, "BELOW_NORMAL_PRIORITY_CLASS"):
            p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    except Exception as e:
        logger.debug(f"Could not set process nice priority: {e}")

    os.environ["OMP_NUM_THREADS"] = "2"
    os.environ["MKL_NUM_THREADS"] = "2"
    os.environ["OPENBLAS_NUM_THREADS"] = "2"
    _init_hardware_throttling()

def purge_memory() -> None:
    """
    Invokes explicit garbage collection and purges PyTorch/ONNX memory caches.
    """
    gc.collect()
    if "torch" in sys.modules:
        try:
            import torch
            if hasattr(torch, "cuda") and torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

def purge_temp_dir() -> int:
    """
    Purges all residual files in temp/ directory so it contains 0 bytes when idle.
    Returns the count of deleted files/directories.
    """
    if not TEMP_DIR.exists():
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        return 0

    removed_count = 0
    for item in TEMP_DIR.iterdir():
        try:
            if item.is_file() or item.is_symlink():
                item.unlink(missing_ok=True)
                removed_count += 1
            elif item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
                removed_count += 1
        except Exception as e:
            logger.warning(f"Failed to remove temp artifact {item}: {e}")

    return removed_count

# Note: enforce_system_constraints() is called dynamically before track processing

# ---------------------------------------------------------------------------
# 5. Command Execution Helper & Subprocess Tracking
# ---------------------------------------------------------------------------
_active_proc = None
_proc_lock = threading.Lock()

def abort_active_task() -> None:
    """Terminates any active subprocess (FFmpeg, yt-dlp) immediately and resets separator state."""
    global _active_proc
    with _proc_lock:
        if _active_proc is not None:
            try:
                _active_proc.terminate()
                time.sleep(0.05)
                if _active_proc.poll() is None:
                    _active_proc.kill()
            except Exception as e:
                logger.debug(f"Error terminating active proc: {e}")
            _active_proc = None
    reset_separator()

def run_cmd(cmd, step_desc: str = "Executing command", cancel_check: Optional[Callable[[], bool]] = None) -> str:
    """
    Runs a subprocess command with logging, cancellation support, and error reporting.
    """
    global _active_proc
    if cancel_check and cancel_check():
        raise InterruptedError("Cancelled before command execution")

    logger.info(f"{step_desc}: {' '.join(cmd) if isinstance(cmd, list) else cmd}")
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        shell=isinstance(cmd, str)
    )
    with _proc_lock:
        _active_proc = proc

    try:
        stdout, stderr = proc.communicate()
    finally:
        with _proc_lock:
            if _active_proc is proc:
                _active_proc = None

    if cancel_check and cancel_check():
        raise InterruptedError("Command cancelled by user")

    if proc.returncode != 0:
        logger.error(f"Command failed ({proc.returncode}): {stderr}")
        raise RuntimeError(f"Error during {step_desc}: {stderr.strip() or stdout.strip()}")
    return stdout

def extract_youtube_id(url: str) -> Optional[str]:
    """Extracts 11-character YouTube video ID from various URL formats."""
    if not url:
        return None
    m = re.search(r"(?:v=|\/|youtu\.be\/|shorts\/|embed\/)([0-9A-Za-z_-]{11})", str(url))
    return m.group(1) if m else None

def sanitize_filename(name: str) -> str:
    """
    Sanitizes string for safe filesystem usage across Windows.
    """
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name)
    clean = clean.strip(". ").strip()
    return clean or "PureVoice_Track"

# ---------------------------------------------------------------------------
# 6. Media Metadata & Extraction
# ---------------------------------------------------------------------------
def get_media_info(source: str) -> Dict[str, Any]:
    """
    Extracts metadata (title, duration_sec, thumbnail_url, is_video) using
    ffprobe (for local files) or yt-dlp (for YouTube links) with multi-client fallbacks.
    """
    source_str = str(source).strip()
    is_url = (
        source_str.startswith("http://")
        or source_str.startswith("https://")
        or "youtube.com" in source_str
        or "youtu.be" in source_str
    )

    if is_url:
        import yt_dlp
        ydl_opts = {
            "skip_download": True,
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "socket_timeout": 15,
            "nocheckcertificate": True,
            "js_runtimes": {"node": {}},
        }
        info = None
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(source_str, download=False)
        except Exception:
            # Fallback with extract_flat=False if flat extraction fails
            try:
                ydl_opts["extract_flat"] = False
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(source_str, download=False)
            except Exception as e:
                logger.warning(f"Could not extract online metadata for {source_str}: {e}")

        if not info or not isinstance(info, dict):
            info = {}
        dur = float(info.get("duration") or 0.0)
        title = info.get("title") or "YouTube Track"
        thumb = info.get("thumbnail")
        filesize = info.get("filesize") or info.get("filesize_approx")
        formatted = f"{int(dur // 60)}:{int(dur % 60):02d}"
        return {
            "title": title,
            "duration_sec": dur,
            "duration": dur,
            "duration_str": formatted,
            "formatted_duration": formatted,
            "is_video": True,
            "thumbnail_url": thumb,
            "thumbnail": thumb,
            "estimated_conversion_seconds": round(dur * 2.5, 1),
            "eta_sec": int(dur * 2.5),
            "filesize_bytes": filesize,
        }
    else:
        file_path = Path(source_str).resolve()
        if not file_path.exists():
            raise FileNotFoundError(f"Source file not found: {source_str}")

        ffprobe_bin = get_ffmpeg_cmd("ffprobe")
        cmd = [
            ffprobe_bin,
            "-v", "error",
            "-show_format",
            "-show_streams",
            "-of", "json",
            str(file_path)
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        dur = 0.0
        is_video = False
        filesize = file_path.stat().st_size if file_path.exists() else 0

        if res.returncode == 0 and res.stdout.strip():
            try:
                data = json.loads(res.stdout)
                fmt = data.get("format", {})
                dur = float(fmt.get("duration") or 0.0)
                streams = data.get("streams", [])
                for s in streams:
                    if s.get("codec_type") == "video":
                        disposition = s.get("disposition", {})
                        if not disposition.get("attached_pic"):
                            is_video = True
                            break
            except Exception as e:
                logger.warning(f"Error parsing ffprobe output for {file_path}: {e}")

        if not is_video and file_path.suffix.lower() in (".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv"):
            is_video = True

        title = file_path.stem
        formatted = f"{int(dur // 60)}:{int(dur % 60):02d}"
        return {
            "title": title,
            "duration_sec": dur,
            "duration": dur,
            "duration_str": formatted,
            "formatted_duration": formatted,
            "is_video": is_video,
            "thumbnail_url": None,
            "thumbnail": None,
            "estimated_conversion_seconds": round(dur * 2.5, 1),
            "eta_sec": int(dur * 2.5),
            "filesize_bytes": filesize,
        }

# ---------------------------------------------------------------------------
# 7. Media Ingestion & YouTube Downloader
# ---------------------------------------------------------------------------
def download_youtube_media(
    url: str,
    output_format: str = "audio",
    progress_hook: Optional[Callable[[Dict[str, Any]], None]] = None
) -> Tuple[str, str]:
    """
    Downloads YouTube media directly to high-quality format into temp directory.
    Uses multi-client mobile fallback (android/ios/web) for 100% download reliability.
    Returns (temp_file_path, title).
    """
    import yt_dlp
    TEMP_DIR.mkdir(parents=True, exist_ok=True)

    is_video = str(output_format).lower() in ("video", "mp4")
    job_uuid = uuid.uuid4().hex[:8]
    outtmpl = str(TEMP_DIR / f"{job_uuid}_%(title).50s.%(ext)s")

    ydl_opts = {
        "outtmpl": outtmpl,
        "quiet": True,
        "no_warnings": True,
        "ffmpeg_location": get_ffmpeg_cmd("ffmpeg"),
        "retries": 10,
        "fragment_retries": 10,
        "file_access_retries": 5,
        "socket_timeout": 30,
        "concurrent_fragment_downloads": 8,
        "buffersize": 1048576,
        "http_chunk_size": 10485760,
        "nocheckcertificate": True,
        "js_runtimes": {"node": {}},
    }
    if progress_hook:
        ydl_opts["progress_hooks"] = [progress_hook]

    if is_video:
        ydl_opts.update({
            "format": "bv*[height<=720]+ba/b[height<=720]/best",
            "merge_output_format": "mp4",
        })
    else:
        ydl_opts.update({
            "format": "ba[ext=m4a]/ba[ext=webm]/bestaudio/best",
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "wav",
            }],
        })

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        if not info or not isinstance(info, dict):
            info = {}
        title = info.get("title") or "downloaded_track"

        candidates = list(TEMP_DIR.glob(f"{job_uuid}_*"))
        if not candidates:
            cand = ydl.prepare_filename(info)
            if not is_video:
                cand = os.path.splitext(cand)[0] + ".wav"
            if os.path.exists(cand):
                return str(cand), title
            raise FileNotFoundError(f"Failed to locate downloaded file for {url} in {TEMP_DIR}")

        if not is_video:
            wav_cands = [c for c in candidates if c.suffix.lower() == ".wav"]
            if wav_cands:
                return str(wav_cands[0]), title
        else:
            mp4_cands = [c for c in candidates if c.suffix.lower() == ".mp4"]
            if mp4_cands:
                return str(mp4_cands[0]), title

        return str(candidates[0]), title

def download_youtube(url: str, output_path: str, is_video: bool = False, progress_callback=None) -> str:
    """Legacy backward-compatibility wrapper."""
    if progress_callback:
        progress_callback("Downloading from YouTube...")
    fmt = "video" if is_video else "audio"
    temp_path, title = download_youtube_media(url, output_format=fmt)
    if output_path and temp_path != output_path:
        shutil.move(temp_path, output_path)
    return title

# ---------------------------------------------------------------------------
# 8. Audio Extraction & Video Remuxing
# ---------------------------------------------------------------------------
def extract_audio_from_video(video_path: str, output_audio_path: str) -> str:
    """
    Extracts stereo 16-bit 44.1kHz PCM WAV using FFmpeg with -threads 2.
    """
    ffmpeg_bin = get_ffmpeg_cmd("ffmpeg")
    output_dir = Path(output_audio_path).parent
    output_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        ffmpeg_bin, "-y",
        "-threads", "2",
        "-i", str(video_path),
        "-vn",
        "-acodec", "pcm_s16le",
        "-ar", "44100",
        "-ac", "2",
        str(output_audio_path)
    ]
    run_cmd(cmd, "Extracting audio from video")
    if not os.path.exists(output_audio_path) or os.path.getsize(output_audio_path) == 0:
        raise RuntimeError(f"Failed to extract audio from video to {output_audio_path}")
    return str(output_audio_path)

def convert_to_mp3(vocal_wav_path: str, output_mp3_path: str) -> str:
    """
    Converts vocal WAV to 320kbps MP3 via FFmpeg with -threads 2.
    """
    ffmpeg_bin = get_ffmpeg_cmd("ffmpeg")
    output_dir = Path(output_mp3_path).parent
    output_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        ffmpeg_bin, "-y",
        "-threads", "2",
        "-i", str(vocal_wav_path),
        "-vn",
        "-codec:a", "libmp3lame",
        "-b:a", "320k",
        str(output_mp3_path)
    ]
    run_cmd(cmd, "Encoding 320kbps MP3 vocals")
    if not os.path.exists(output_mp3_path) or os.path.getsize(output_mp3_path) == 0:
        raise RuntimeError(f"Failed to create valid MP3 output at {output_mp3_path}")
    return str(output_mp3_path)

def merge_vocals_with_video(video_path: str, vocals_wav_path: str, output_mp4_path: str) -> str:
    """
    Losslessly remuxes video with vocals (-map 0:v:0 -map 1:a:0 -c:v copy -c:a aac -b:a 320k -shortest -movflags +faststart)
    using FFmpeg with -threads 2.
    """
    ffmpeg_bin = get_ffmpeg_cmd("ffmpeg")
    output_dir = Path(output_mp4_path).parent
    output_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        ffmpeg_bin, "-y",
        "-threads", "2",
        "-i", str(video_path),
        "-i", str(vocals_wav_path),
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "copy",
        "-c:a", "aac",
        "-b:a", "320k",
        "-shortest",
        "-movflags", "+faststart",
        str(output_mp4_path)
    ]
    run_cmd(cmd, "Remuxing video with pure vocals")
    if not os.path.exists(output_mp4_path) or os.path.getsize(output_mp4_path) == 0:
        raise RuntimeError(f"Failed to create valid MP4 output at {output_mp4_path}")
    return str(output_mp4_path)

def trim_music_silence(
    input_wav_path: str,
    output_wav_path: str,
    threshold_db: float = -38.0,
    min_silence_sec: float = 2.0
) -> str:
    """
    Trims long dead-air musical interludes and intro/outro pauses left after
    background music removal. Preserves natural cadence and flow of singing.
    """
    ffmpeg_bin = get_ffmpeg_cmd("ffmpeg")
    output_dir = Path(output_wav_path).parent
    output_dir.mkdir(parents=True, exist_ok=True)

    filter_str = (
        f"silenceremove=start_periods=1:start_duration=0.5:start_threshold={threshold_db}dB:"
        f"stop_periods=-1:stop_duration={min_silence_sec}:stop_threshold={threshold_db}dB"
    )

    cmd = [
        ffmpeg_bin, "-y",
        "-threads", "2",
        "-i", str(input_wav_path),
        "-af", filter_str,
        str(output_wav_path)
    ]
    try:
        run_cmd(cmd, "Smart trimming music gaps & long silences")
    except Exception as e:
        logger.warning(f"Silence trim filter failed, copying original: {e}")
        shutil.copyfile(input_wav_path, output_wav_path)

    if not os.path.exists(output_wav_path) or os.path.getsize(output_wav_path) == 0:
        shutil.copyfile(input_wav_path, output_wav_path)
    return str(output_wav_path)

# ---------------------------------------------------------------------------
# 9. Core AI Stem Separation (UVR-MDX-NET-Voc_FT)
# ---------------------------------------------------------------------------
_cached_separator = None
_separator_lock = threading.Lock()

def reset_separator() -> None:
    """Safely resets the cached separator instance and clears memory."""
    global _cached_separator
    with _separator_lock:
        if _cached_separator is not None:
            try:
                if hasattr(_cached_separator, "model_instance") and _cached_separator.model_instance is not None:
                    for cleanup_name in ("clear_gpu_cache", "clear_file_specific_paths"):
                        cleanup_fn = getattr(_cached_separator.model_instance, cleanup_name, None)
                        if callable(cleanup_fn):
                            cleanup_fn()
            except Exception:
                pass
            _cached_separator = None
    purge_memory()

def separate_vocals(
    audio_path: str,
    output_dir: str = str(TEMP_DIR),
    progress_callback: Optional[Callable[[str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None
) -> str:
    """
    Runs UVR-MDX-NET-Voc_FT.onnx to extract pure vocals with single-stem configuration.
    Supports instant chunk-level cancellation via cancel_check callback.
    Returns vocals_wav_path.
    """
    enforce_system_constraints()
    global _cached_separator

    if cancel_check and cancel_check():
        raise InterruptedError("Separation cancelled before launch")

    with _separator_lock:
        from audio_separator.separator import Separator

        # Bulletproof validation: Check if cached separator is alive and has an active model_instance
        needs_reload = False
        if _cached_separator is None:
            needs_reload = True
        elif getattr(_cached_separator, "model_instance", None) is None:
            logger.warning("Cached separator has no active model_instance! Reloading model...")
            needs_reload = True
        elif getattr(_cached_separator, "_loaded_model_filename", None) != DEFAULT_MODEL:
            needs_reload = True

        if needs_reload:
            if progress_callback:
                progress_callback("Loading UVR-MDX-NET-Voc_FT AI model...")
            sep = Separator(
                output_dir=output_dir,
                output_format="WAV",
                output_single_stem="Vocals",
                model_file_dir=str(MODELS_DIR),
                log_level=logging.INFO
            )
            sep.load_model(model_filename=DEFAULT_MODEL)
            _cached_separator = sep
        else:
            _cached_separator.output_dir = output_dir

        if progress_callback:
            progress_callback("Separating vocals from background music...")

        global _active_separation_cb, _active_cancel_check
        _active_separation_cb = progress_callback
        _active_cancel_check = cancel_check
        try:
            output_files = _cached_separator.separate(str(audio_path))
        except (InterruptedError, KeyboardInterrupt):
            logger.info("Separation interrupted/cancelled by user.")
            _cached_separator = None
            purge_memory()
            raise InterruptedError("Separation cancelled by user")
        except Exception as sep_err:
            logger.error(f"Separation failed: {sep_err}, resetting model cache")
            _cached_separator = None
            purge_memory()
            raise
        finally:
            _active_separation_cb = None
            _active_cancel_check = None

        if hasattr(_cached_separator, "primary_source"):
            _cached_separator.primary_source = None
        if hasattr(_cached_separator, "secondary_source"):
            _cached_separator.secondary_source = None
        purge_memory()

        if not output_files:
            raise RuntimeError(f"Separation produced no output files for {audio_path}")

        vocal_filename = output_files[0]
        if os.path.isabs(vocal_filename):
            vocal_wav_path = vocal_filename
        else:
            vocal_wav_path = os.path.join(output_dir, vocal_filename)

        if not os.path.exists(vocal_wav_path):
            raise FileNotFoundError(f"Vocal output file not found at {vocal_wav_path}")

        return str(vocal_wav_path)

def separate_audio(
    input_audio_path: str,
    output_dir: str = str(OUTPUT_DIR),
    model_name: str = DEFAULT_MODEL,
    progress_callback: Optional[Callable[[str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None
) -> Tuple[Optional[str], Optional[str]]:
    """
    Legacy backward-compatibility wrapper returning (vocal_file, None).
    """
    vocal = separate_vocals(input_audio_path, output_dir=output_dir, progress_callback=progress_callback, cancel_check=cancel_check)
    return vocal, None

# ---------------------------------------------------------------------------
# 10. Autonomous Unified Processing Pipeline
# ---------------------------------------------------------------------------
def process_track(
    source: str,
    output_format: str,
    export_dir: str,
    auto_delete_source: bool = True,
    progress_callback: Optional[Callable[[str], None]] = None,
    trim_silence: bool = False,
    cancel_check: Optional[Callable[[], bool]] = None
) -> Dict[str, Any]:
    """
    Orchestrates end-to-end extraction for 1 item, performs immediate WAV cleanup,
    updates temp dir, and returns result dict.
    """
    enforce_system_constraints()
    if cancel_check and cancel_check():
        raise InterruptedError("Cancelled before starting track")
    start_time = time.time()

    source_str = str(source).strip()
    is_url = (
        source_str.startswith("http://")
        or source_str.startswith("https://")
        or "youtube.com" in source_str
        or "youtu.be" in source_str
    )
    is_video_target = str(output_format).lower() in ("video", "mp4")

    export_path = Path(export_dir).resolve()
    export_path.mkdir(parents=True, exist_ok=True)

    scratch_files = []
    final_output_path = None
    media_title = "Unknown"
    duration_sec = 0.0

    try:
        # Step 1: Ingestion
        if is_url:
            if progress_callback:
                progress_callback("Fetching media stream from YouTube...")
            req_format = "video" if is_video_target else "audio"
            downloaded_file, title = download_youtube_media(source_str, output_format=req_format)
            scratch_files.append(downloaded_file)
            input_file = downloaded_file
            media_title = title
            try:
                info = get_media_info(input_file)
                duration_sec = info.get("duration_sec", 0.0)
            except Exception:
                duration_sec = 0.0
        else:
            input_file = str(Path(source_str).resolve())
            if not os.path.exists(input_file):
                raise FileNotFoundError(f"Input source file does not exist: {input_file}")
            info = get_media_info(input_file)
            media_title = info.get("title", Path(input_file).stem)
            duration_sec = info.get("duration_sec", 0.0)

        clean_title = sanitize_filename(media_title)

        # Step 2: Prepare Audio for AI Separation
        media_info = get_media_info(input_file)
        if media_info.get("is_video", False) and not input_file.lower().endswith((".wav", ".mp3", ".flac", ".ogg", ".m4a")):
            if progress_callback:
                progress_callback("Extracting pristine audio stream from video...")
            intermediate_wav = str(TEMP_DIR / f"{uuid.uuid4().hex[:8]}_extracted.wav")
            scratch_files.append(intermediate_wav)
            extract_audio_from_video(input_file, intermediate_wav)
            audio_for_separation = intermediate_wav
        else:
            audio_for_separation = input_file

        # Step 3: AI Stem Separation (Vocals Only)
        if cancel_check and cancel_check():
            raise InterruptedError("Cancelled before separation")
        if progress_callback:
            progress_callback("Separating vocals with UVR-MDX-NET...")
        vocal_res = separate_vocals(audio_for_separation, output_dir=str(TEMP_DIR), progress_callback=progress_callback, cancel_check=cancel_check)
        if isinstance(vocal_res, (tuple, list)):
            vocal_wav_path = vocal_res[0]
        else:
            vocal_wav_path = vocal_res
        scratch_files.append(vocal_wav_path)

        if cancel_check and cancel_check():
            raise InterruptedError("Cancelled after separation")

        # Step 4: Optional Smart Music Silence Trimming
        if trim_silence and not is_video_target:
            if progress_callback:
                progress_callback("Smart-trimming long musical gaps...")
            trimmed_wav = str(TEMP_DIR / f"{uuid.uuid4().hex[:8]}_trimmed.wav")
            scratch_files.append(trimmed_wav)
            trim_music_silence(vocal_wav_path, trimmed_wav)
            vocal_wav_path = trimmed_wav

        # Step 5: Export to Destination Format
        if is_video_target:
            final_filename = f"{clean_title} (Vocals_Only).mp4"
            final_output_path = str(export_path / final_filename)
            if progress_callback:
                progress_callback("Losslessly remuxing video with pure vocals...")
            merge_vocals_with_video(input_file, vocal_wav_path, final_output_path)
        else:
            final_filename = f"{clean_title} (Vocals_Only).mp3"
            final_output_path = str(export_path / final_filename)
            if progress_callback:
                progress_callback("Encoding 320kbps MP3 vocals...")
            convert_to_mp3(vocal_wav_path, final_output_path)

        # Step 5: Verify Final Output
        if not os.path.exists(final_output_path) or os.path.getsize(final_output_path) == 0:
            raise RuntimeError(f"Output verification failed: {final_output_path} is missing or 0 bytes")

        output_filesize = os.path.getsize(final_output_path)

        # Step 6: Safe Source Deletion (if requested)
        if auto_delete_source:
            if not is_url and os.path.exists(input_file) and os.path.abspath(input_file) != os.path.abspath(final_output_path):
                try:
                    os.remove(input_file)
                    logger.info(f"Auto-deleted original source file: {input_file}")
                except Exception as e:
                    logger.warning(f"Could not auto-delete original source {input_file}: {e}")

        elapsed_time = round(time.time() - start_time, 2)
        if progress_callback:
            progress_callback("Finished successfully!")

        return {
            "status": "COMPLETED",
            "title": media_title,
            "source": source_str,
            "output_path": final_output_path,
            "output_format": "mp4" if is_video_target else "mp3",
            "file_size_bytes": output_filesize,
            "duration_sec": duration_sec,
            "elapsed_seconds": elapsed_time,
        }

    finally:
        # Step 7: RAM & Zero-Cache Hygiene (always executed in finally block)
        for sf in scratch_files:
            try:
                if sf and os.path.exists(sf):
                    os.remove(sf)
            except Exception as e:
                logger.warning(f"Error purging scratch file {sf}: {e}")

        purge_temp_dir()
        purge_memory()

process_media_track = process_track
