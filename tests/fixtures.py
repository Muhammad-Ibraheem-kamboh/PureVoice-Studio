"""Test fixtures and synthetic media generation utilities for PureVoice Studio E2E tests."""
import os
import sys
import wave
import math
import struct
import shutil
import tempfile
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

# Locate ffmpeg / ffprobe
def get_ffmpeg_path() -> str:
    # First check PATH
    ffmpeg_cmd = shutil.which("ffmpeg")
    if ffmpeg_cmd:
        return ffmpeg_cmd
    # Check winget path
    winget_ffmpeg_bins = list(Path.home().glob("AppData/Local/Microsoft/WinGet/Packages/**/bin/ffmpeg.exe"))
    if winget_ffmpeg_bins:
        return str(winget_ffmpeg_bins[0])
    return "ffmpeg"


def get_ffprobe_path() -> str:
    ffprobe_cmd = shutil.which("ffprobe")
    if ffprobe_cmd:
        return ffprobe_cmd
    winget_ffprobe_bins = list(Path.home().glob("AppData/Local/Microsoft/WinGet/Packages/**/bin/ffprobe.exe"))
    if winget_ffprobe_bins:
        return str(winget_ffprobe_bins[0])
    return "ffprobe"


def create_synthetic_wav(output_path: str, duration_sec: float = 1.0, freq: float = 440.0, sample_rate: int = 44100) -> str:
    """Creates a genuine 16-bit stereo PCM WAV file with a pure sine wave."""
    output_path = os.path.abspath(output_path)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    num_samples = int(duration_sec * sample_rate)
    amplitude = 16000 # ~0.5 peak amplitude for 16-bit signed PCM

    with wave.open(output_path, "wb") as wav_file:
        wav_file.setnchannels(2) # Stereo
        wav_file.setsampwidth(2) # 16-bit
        wav_file.setframerate(sample_rate)
        
        frames = bytearray()
        for i in range(num_samples):
            t = float(i) / sample_rate
            val = int(amplitude * math.sin(2.0 * math.pi * freq * t))
            # 2 channels (stereo), 16-bit signed little-endian
            frames.extend(struct.pack("<hh", val, val))
        wav_file.writeframes(frames)
    
    return output_path


def create_synthetic_mp4(output_path: str, duration_sec: float = 1.0) -> str:
    """Creates a genuine H.264/AAC MP4 video file using FFmpeg."""
    output_path = os.path.abspath(output_path)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    ffmpeg_bin = get_ffmpeg_path()
    
    cmd = [
        ffmpeg_bin, "-y",
        "-f", "lavfi", "-i", f"testsrc=duration={duration_sec}:size=320x240:rate=10",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration_sec}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        output_path
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0 or not os.path.exists(output_path):
        raise RuntimeError(f"Failed to generate synthetic MP4: {res.stderr}")
    return output_path


def create_zero_byte_file(output_path: str) -> str:
    """Creates a 0-byte file."""
    output_path = os.path.abspath(output_path)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "wb") as f:
        pass
    return output_path


def get_media_streams(file_path: str) -> list[dict]:
    """Uses ffprobe to list media streams (codec_type, codec_name, bit_rate, etc.)."""
    ffprobe_bin = get_ffprobe_path()
    cmd = [
        ffprobe_bin,
        "-v", "error",
        "-show_streams",
        "-show_format",
        "-of", "json",
        file_path
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        return []
    import json
    try:
        data = json.loads(res.stdout)
        return data.get("streams", [])
    except Exception:
        return []


def get_media_format_info(file_path: str) -> dict:
    """Uses ffprobe to inspect container format and overall bitrate."""
    ffprobe_bin = get_ffprobe_path()
    cmd = [
        ffprobe_bin,
        "-v", "error",
        "-show_format",
        "-of", "json",
        file_path
    ]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        return {}
    import json
    try:
        data = json.loads(res.stdout)
        return data.get("format", {})
    except Exception:
        return {}


class MockSeparator:
    """Mock for audio_separator.separator.Separator to allow rapid end-to-end testing
    without running multi-minute ONNX neural inference during automated test runs.
    """
    def __init__(self, output_dir: str = "", output_format: str = "WAV", model_file_dir: str = "", log_level=None):
        self.output_dir = output_dir or tempfile.gettempdir()
        self.output_format = output_format.upper()
        self.model_file_dir = model_file_dir
        self.model_filename = None

    def load_model(self, model_filename: str = "UVR-MDX-NET-Voc_FT.onnx"):
        self.model_filename = model_filename

    def separate(self, input_audio_path: str) -> list[str]:
        base_name = Path(input_audio_path).stem
        ext = ".wav" if self.output_format == "WAV" else ".mp3"
        vocal_filename = f"{base_name}_(Vocals)_{self.model_filename or 'model'}{ext}"
        vocal_full_path = os.path.join(self.output_dir, vocal_filename)
        
        # Create genuine audio file for the vocal stem
        if ext == ".wav":
            create_synthetic_wav(vocal_full_path, duration_sec=1.0, freq=523.25)
        else:
            # MP3
            temp_wav = os.path.join(self.output_dir, f"{base_name}_temp.wav")
            create_synthetic_wav(temp_wav, duration_sec=1.0, freq=523.25)
            ffmpeg_bin = get_ffmpeg_path()
            subprocess.run([ffmpeg_bin, "-y", "-i", temp_wav, "-b:a", "320k", vocal_full_path],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if os.path.exists(temp_wav):
                os.remove(temp_wav)
                
        return [vocal_filename]
