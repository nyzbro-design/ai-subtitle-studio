# AI Subtitle Studio (Low-End Hardware Optimized)

A production-ready local subtitle generation, translation, and video export application designed for **8 GB RAM** systems and **NVIDIA GPUs** with limited VRAM.

## Key Optimizations
- **Speech Recognition (`engine/asr.py`)**: Uses `faster-whisper` + CTranslate2 (`small` default, `base` fallback, `tiny` emergency low-memory). Auto-detects NVIDIA GPU & VRAM, selects `int8_float16` on limited VRAM or `int8` on CPU fallback, starts with `batch_size=1` and `beam_size=1`, reuses the loaded model across jobs, and releases unused memory between jobs.
- **Translation (`engine/translator.py`)**: Uses **Google Cloud Translation API** (Chinese → Khmer, English → Khmer, and more) with zero local translation model RAM overhead while preserving exact segment timing.
- **Timestamps & Optional Alignment (`engine/aligner.py`)**: Generates accurate segment timestamps and runs WhisperX alignment **only** when installed and sufficient RAM/VRAM is free.
- **Batch Processing (`engine/queue_manager.py`, `engine/state_store.py`)**: Unlimited file selection, background queue processing 1 video at a time, 5-minute chunked audio extraction, immediate SRT saving, and SQLite chunk-checkpoint resume on interruption.
- **Video Export (`engine/exporter.py`)**: Uses FFmpeg with automatic NVIDIA NVENC (`h264_nvenc`) detection and `libx264` CPU fallback. Never overwrites original videos.
- **Hardware Monitor (`engine/hardware.py`)**: Live GPU %, VRAM, RAM, and real-time speed (`x`) monitoring with automatic load reduction under memory pressure.

## Quick Start
1. Ensure **Python 3.10+** and **FFmpeg** are installed and on your `PATH`.
2. Double-click `launch.bat` (Windows) or run `./launch.sh` (Linux/macOS), or manually:
   ```bash
   pip install -r requirements.txt
   python run.py
   ```
3. Open **Settings** in the top-right corner to enter your Google Cloud Translation API Key (or set `GOOGLE_TRANSLATE_API_KEY` / `GOOGLE_APPLICATION_CREDENTIALS`).
