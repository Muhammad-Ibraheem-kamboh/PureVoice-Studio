import os
import sys
import uuid
import threading
import logging
import shutil
import psutil
from pathlib import Path

# Set process priority to Below Normal so Windows UI, mouse, and browser NEVER lag
try:
    p = psutil.Process()
    p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
except Exception as e:
    pass
from flask import Flask, render_template, request, jsonify, send_from_directory
from werkzeug.utils import secure_filename

import separator_engine as engine

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024  # Max 500 MB upload

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("App")

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
OUTPUT_DIR = BASE_DIR / "outputs"
TEMP_DIR = BASE_DIR / "temp"

for d in [UPLOAD_DIR, OUTPUT_DIR, TEMP_DIR]:
    d.mkdir(parents=True, exist_ok=True)

# Jobs dictionary: job_id -> {status, message, output_file, is_video, error}
jobs = {}


def process_task(job_id, source_type, file_path=None, youtube_url=None, output_mode="audio"):
    try:
        def update_status(msg):
            logger.info(f"[{job_id}] {msg}")
            jobs[job_id]["message"] = msg

        jobs[job_id]["status"] = "processing"

        input_media_path = None
        media_title = "pure_vocal_track"
        is_input_video = False

        if source_type == "youtube":
            is_req_video = (output_mode == "video")
            ext = "mp4" if is_req_video else "mp3"
            download_template = str(TEMP_DIR / f"{job_id}_input.%(ext)s")
            media_title = engine.download_youtube(
                youtube_url,
                download_template,
                is_video=is_req_video,
                progress_callback=update_status
            )
            # Find the actual downloaded file
            matching = list(TEMP_DIR.glob(f"{job_id}_input.*"))
            if not matching:
                raise RuntimeError("Could not find downloaded YouTube media file.")
            input_media_path = str(matching[0])
            is_input_video = is_req_video
        else:
            input_media_path = file_path
            ext = os.path.splitext(file_path)[1].lower()
            is_input_video = ext in [".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv"]
            media_title = os.path.splitext(os.path.basename(file_path))[0]

        # Step 2: Ensure we have an audio file for the AI model
        update_status("Preparing audio stream...")
        audio_for_ai = input_media_path

        if is_input_video:
            extracted_audio = str(TEMP_DIR / f"{job_id}_extracted.wav")
            engine.extract_audio_from_video(input_media_path, extracted_audio)
            audio_for_ai = extracted_audio

        # Step 3: Run AI separation
        vocal_wav, inst_wav = engine.separate_audio(
            audio_for_ai,
            output_dir=str(OUTPUT_DIR),
            progress_callback=update_status
        )

        if not vocal_wav or not os.path.exists(vocal_wav):
            raise RuntimeError("Vocal separation completed but vocal track file was not found.")

        # Step 4: Finalize output
        final_filename = ""
        sanitized_title = "".join(c for c in media_title if c.isalnum() or c in (" ", "-", "_")).strip()
        if not sanitized_title:
            sanitized_title = "vocal_track"

        if output_mode == "video" and is_input_video:
            update_status("Muxing pure vocals into original video...")
            final_filename = f"{sanitized_title}_(Vocals_Only).mp4"
            final_path = str(OUTPUT_DIR / final_filename)
            engine.merge_vocals_with_video(input_media_path, vocal_wav, final_path)
            jobs[job_id]["is_video"] = True
        else:
            update_status("Finalizing audio file...")
            final_filename = f"{sanitized_title}_(Vocals_Only).mp3"
            final_path = str(OUTPUT_DIR / final_filename)
            # Move or rename vocal file
            if os.path.exists(final_path):
                os.remove(final_path)
            shutil.move(vocal_wav, final_path)
            jobs[job_id]["is_video"] = False

        # Cleanup instrumental file to save disk space
        if inst_wav and os.path.exists(inst_wav):
            try:
                os.remove(inst_wav)
            except Exception:
                pass

        jobs[job_id]["status"] = "completed"
        jobs[job_id]["message"] = "Vocal extraction complete!"
        jobs[job_id]["output_file"] = final_filename

    except Exception as e:
        logger.exception("Error during processing:")
        jobs[job_id]["status"] = "failed"
        jobs[job_id]["error"] = str(e)
        jobs[job_id]["message"] = f"Failed: {str(e)}"


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/process", methods=["POST"])
def start_process():
    source_type = request.form.get("source_type", "upload")
    output_mode = request.form.get("output_mode", "audio")  # "audio" or "video"
    youtube_url = request.form.get("youtube_url", "").strip()

    job_id = str(uuid.uuid4())[:8]
    jobs[job_id] = {
        "status": "queued",
        "message": "Starting process...",
        "output_file": None,
        "is_video": False,
        "error": None
    }

    uploaded_path = None
    if source_type == "upload":
        if "file" not in request.files:
            return jsonify({"error": "No file uploaded"}), 400
        file = request.files["file"]
        if file.filename == "":
            return jsonify({"error": "Empty filename"}), 400

        filename = secure_filename(file.filename)
        uploaded_path = str(UPLOAD_DIR / f"{job_id}_{filename}")
        file.save(uploaded_path)
    elif source_type == "youtube":
        if not youtube_url:
            return jsonify({"error": "Please enter a YouTube URL"}), 400

    thread = threading.Thread(
        target=process_task,
        args=(job_id, source_type, uploaded_path, youtube_url, output_mode),
        daemon=True
    )
    thread.start()

    return jsonify({"job_id": job_id})


@app.route("/api/status/<job_id>")
def get_status(job_id):
    job = jobs.get(job_id)
    if not job:
        return jsonify({"error": "Job not found"}), 404
    return jsonify(job)


@app.route("/outputs/<path:filename>")
def serve_output(filename):
    return send_from_directory(str(OUTPUT_DIR), filename, as_attachment=False)


@app.route("/download/<path:filename>")
def download_output(filename):
    return send_from_directory(str(OUTPUT_DIR), filename, as_attachment=True)


@app.route("/assets/<path:filename>")
def serve_assets(filename):
    return send_from_directory(str(BASE_DIR / "assets"), filename, as_attachment=False)


if __name__ == "__main__":
    print("=" * 60)
    print(" PureVoice Studio - Music-Free Vocal Extractor ")
    print(" Open your browser and go to: http://127.0.0.1:5000")
    print("=" * 60)
    app.run(host="127.0.0.1", port=5000, debug=False)
