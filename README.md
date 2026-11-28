# PureVoice Studio Pro

![PureVoice Studio Banner](assets/purevoice_studio_logo_fullhd_1920x1080.png)

High-performance AI Vocal Isolation, YouTube Stem Extractor & Smart Music Gap Trimmer.

## PureVoice Studio Cloud & Desktop UI

## What you have
- A **Colab notebook** that runs the heavy AI processing on a free GPU.
- Inside the notebook a **Gradio web UI** (or simple form) where you paste a YouTube link, pick an output format (mp3 / mp4), enable *smart‑trim* and hit **Run**.
- The processed files are automatically saved to your Google Drive folder `PureVoice_Studio_Outputs/` (subfolders `Vocals_Audio` and `Vocals_Video`).

## How to use it
1. **Open the notebook** – click the shortcut on your desktop **PureVoice Colab** or open this URL directly in a browser:
   https://colab.research.google.com/drive/1yL2rqp_mhJydpJULNhui8iPgN2GhMl6D
2. **Run *Step 1*** – installs dependencies and mounts your Google Drive (you’ll be asked to sign‑in). Accept the permission prompt.
3. **Run *Step 2*** – a form appears. Paste the YouTube URL, choose the output format, toggle *Smart Trim* if you want the audio trimmed automatically, then click **Run**.
4. **Wait a few seconds** – the GPU does the work (≈30 s for a 10‑minute track). The notebook shows the path of the saved file.
5. **Find your result** – open the Drive folder `PureVoice_Studio_Outputs/` (you’ll see sub‑folders `Vocals_Audio` or `Vocals_Video`).

## Optional: native Windows launcher
If you prefer a single‑click Windows shortcut that opens the notebook, we’ve created one on your desktop (named **PureVoice Colab**). Double‑click it to launch the UI instantly.

## No extra cost
All steps use the free tier of Google Colab and your existing Google Drive – no paid services are required.

---
If you need anything else (e.g., a packaged `.exe` that launches the notebook or further UI tweaks), just let me know!