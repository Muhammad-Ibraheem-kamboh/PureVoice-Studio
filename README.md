<div align="center">

<img src="assets/purevoice_studio_icon.svg" alt="PureVoice Studio Pro Logo" width="96" />

# PureVoice Studio Pro

**High-Fidelity AI Vocal Isolation, YouTube Stem Extraction & Smart Silence Trimmer**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Web_UI-Flask-0F172A?style=for-the-badge&logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![PyTorch & ONNX](https://img.shields.io/badge/AI-PyTorch_%2F_ONNX-10B981?style=for-the-badge&logo=pytorch&logoColor=white)](https://onnxruntime.ai/)
[![Portfolio](https://img.shields.io/badge/Portfolio-ibrahim--abdaal--portfolio.vercel.app-11120F?style=for-the-badge&logo=vercel&logoColor=C8F169)](https://ibrahim-abdaal-portfolio.vercel.app/work/purevoice-studio)

![PureVoice Studio Banner](assets/purevoice_studio_logo_fullhd_1920x1080.png)

</div>

---

## Overview

**PureVoice Studio Pro** isolates clean vocal tracks from songs, lectures, Qawwalis, and Naats across two runtimes:

1. **Local Desktop & Web Studio** (`desktop_app.py`, `app.py`, `separator_engine.py`)
   - CustomTkinter desktop queue GUI with Daylight/Night themes and SQLite history (`core/history_db.py`, `core/queue_worker.py`)
   - Local Flask web interface (`templates/index.html`) bound strictly to `127.0.0.1:5000`
   - Hardware-throttled inference (`torch.set_num_threads(2)`, ONNX intra-op caps, `BELOW_NORMAL_PRIORITY_CLASS`, FFmpeg `-threads 2`) with zero-cache temp buffer cleanup
   - Supports `320 kbps` MP3 export, lossless MP4 vocal remuxing, and smart silence gap trimming
2. **Cloud GPU Notebook** (`PureVoice_Cloud.ipynb`)
   - Google Colab Gradio notebook for fast GPU extraction directly into Google Drive (`PureVoice_Studio_Outputs/`)

---

## Quickstart (Local)

```bash
git clone https://github.com/Muhammad-Ibraheem-kamboh/PureVoice-Studio.git
cd PureVoice-Studio
python app.py          # Local Flask Web UI at http://127.0.0.1:5000
# or
python desktop_app.py  # Native CustomTkinter Desktop Studio
```

---

Built by **[Muhammad Ibrahim (Abdaal)](https://ibrahim-abdaal-portfolio.vercel.app)**
