from __future__ import annotations

import logging
import os
import re
import threading
import time
import wave
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import numpy as np
import requests
from requests.adapters import HTTPAdapter

from .config import MODELS_DIR, EngineSettings
from .hardware import HardwareMonitor
from .srt_utils import SubtitleSegment

os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "60")
os.environ.setdefault("HF_HUB_ETAG_TIMEOUT", "20")
logger = logging.getLogger("ai_subtitle_studio.asr")

MODEL_CASCADE = ["small", "base", "tiny"]
SENSEVOICE_REPO = "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
_SV_TAG_RE = re.compile(r"<\|[^|]+\|>")


def _load_wav_as_float32(wav_path: Path) -> np.ndarray:
    """
    Load 16kHz mono PCM16 WAV directly via stdlib wave + numpy,
    with gentle gain normalization so soft dialogue is never missed.
    """
    with wave.open(str(wav_path), "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        if wf.getnchannels() > 1:
            audio = audio.reshape(-1, wf.getnchannels()).mean(axis=1)
        if len(audio) > 0:
            peak = float(np.max(np.abs(audio)))
            if 1e-4 < peak < 0.65:
                gain = min(6.0, 0.85 / peak)
                audio = np.clip(audio * gain, -1.0, 1.0).astype(np.float32)
        return audio


class ASREngine:
    """
    Multi-Engine Speech Recognition:
    1. SenseVoice (Fast Offline - Free, Default) via sherpa-onnx + Silero VAD
    2. Deepgram Nova-3 / Nova-2 (Cloud - Fast) via Deepgram REST API
    3. Whisper (Local - Free) via faster-whisper + CTranslate2
    """

    def __init__(self, hardware: HardwareMonitor, settings: EngineSettings) -> None:
        self.hardware = hardware
        self.settings = settings
        self._lock = threading.Lock()
        self._sv_lock = threading.Lock()
        self._whisper_lock = threading.Lock()
        self._model = None
        self._batched_model = None
        self._loaded_key: Optional[Tuple[str, str, str]] = None
        self._forced_cpu = False
        self._sv_recognizer = None
        self._sv_lang: Optional[str] = None
        self._rr_counter = 0
        self._rr_lock = threading.Lock()
        self._local = threading.local()

    def _resolve_target_profile(self) -> Tuple[str, str, str]:
        snap = self.hardware.get_snapshot(
            ram_soft_limit=self.settings.ram_soft_limit_pct,
            ram_hard_limit=self.settings.ram_hard_limit_pct,
            vram_soft_limit=self.settings.vram_soft_limit_pct,
            vram_hard_limit=self.settings.vram_hard_limit_pct,
        )

        pref = self.settings.preferred_model
        if pref == "auto":
            model_size = snap.recommended_model
        elif snap.pressure_level == "critical":
            model_size = "tiny"
        elif snap.pressure_level == "elevated" and pref == "small":
            model_size = "base"
        else:
            model_size = pref

        device = "cuda" if (not self._forced_cpu and getattr(snap, "cuda_compatible", False) and getattr(snap, "recommended_device", "cpu") == "cuda") else "cpu"
        if self.settings.compute_mode == "auto":
            compute_type = snap.recommended_compute_type
        elif self.settings.compute_mode == "int8":
            compute_type = "int8"
        else:
            compute_type = self.settings.compute_mode if device == "cuda" else "int8"

        return model_size, device, compute_type

    def _load_model(self, model_size: str, device: str, compute_type: str):
        key = (model_size, device, compute_type)
        if self._model is not None and self._loaded_key == key:
            return self._model

        if self._model is not None:
            self._model = None
            self._loaded_key = None
            self.hardware.release_memory()

        from faster_whisper import WhisperModel  # type: ignore

        attempts = [(model_size, device, compute_type)]
        if device != "cpu":
            attempts.append((model_size, "cpu", "int8"))
        if model_size != "tiny":
            attempts.append(("tiny", "cpu", "int8"))

        last_exc: Optional[Exception] = None
        for m_size, dev, c_type in attempts:
            try:
                logger.info("Loading faster-whisper model=%s device=%s compute_type=%s", m_size, dev, c_type)
                kwargs = {
                    "device": dev,
                    "compute_type": c_type,
                    "download_root": str(MODELS_DIR),
                }
                if dev == "cpu":
                    kwargs["cpu_threads"] = max(2, min(8, os.cpu_count() or 4))
                self._model = WhisperModel(m_size, **kwargs)
                self._batched_model = None
                self._loaded_key = (m_size, dev, c_type)
                return self._model
            except Exception as exc:
                last_exc = exc
                logger.warning("Whisper load failed (%s/%s/%s): %s — trying fallback...", m_size, dev, c_type, exc)
        if last_exc:
            raise last_exc
        raise RuntimeError("Failed to load Whisper model.")

    def unload_model(self) -> None:
        with self._lock:
            self._model = None
            self._loaded_key = None
            self._sv_recognizer = None
            self._sv_lang = None
            self.hardware.release_memory()

    @staticmethod
    def _normalize_asr_lang(source_lang: str) -> Optional[str]:
        if not source_lang or source_lang == "auto":
            return None
        if source_lang in ("zh", "zh-CN", "zh-TW", "yue"):
            return "zh"
        return source_lang.split("-")[0]

    @staticmethod
    def _normalize_sensevoice_lang(source_lang: str) -> str:
        if not source_lang or source_lang == "auto":
            return "auto"
        if source_lang in ("zh", "zh-CN", "zh-TW"):
            return "zh"
        if source_lang in ("yue", "en", "ja", "ko"):
            return source_lang
        return "auto"

    def _load_sensevoice(self, sv_lang: str, status_callback: Optional[Callable[[str], None]] = None):
        if self._sv_recognizer is not None and self._sv_lang == sv_lang:
            return self._sv_recognizer

        import sherpa_onnx  # type: ignore
        from huggingface_hub import hf_hub_download  # type: ignore

        sv_dir = MODELS_DIR / "sensevoice"
        sv_dir.mkdir(parents=True, exist_ok=True)
        model_file = sv_dir / "model.int8.onnx"
        tokens_file = sv_dir / "tokens.txt"

        if not model_file.exists() or not tokens_file.exists():
            if status_callback:
                logger.info("Downloading SenseVoice (Fast Offline)...")
                status_callback("Preparing...")
            hf_hub_download(repo_id=SENSEVOICE_REPO, filename="model.int8.onnx", local_dir=str(sv_dir))
            hf_hub_download(repo_id=SENSEVOICE_REPO, filename="tokens.txt", local_dir=str(sv_dir))

        if status_callback:
            logger.info("Loading SenseVoice (Fast Offline)...")
            status_callback("Preparing...")

        cpu_threads = max(4, min(12, os.cpu_count() or 8))
        self._sv_recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(model_file),
            tokens=str(tokens_file),
            num_threads=cpu_threads,
            use_itn=True,
            language=sv_lang,
            debug=False,
        )
        self._sv_lang = sv_lang
        return self._sv_recognizer

    @staticmethod
    def _trim_slice_bounds(audio_array: np.ndarray, s_idx: int, e_idx: int) -> Tuple[int, int]:
        """Trim leading/trailing near-silence inside a VAD slice so speech timestamps match actual voice onset."""
        seg = audio_array[s_idx:e_idx]
        if len(seg) < 1600:
            return s_idx, e_idx
        win = 320  # 20ms at 16kHz
        n_frames = len(seg) // win
        if n_frames <= 4:
            return s_idx, e_idx
        frames = np.abs(seg[: n_frames * win]).reshape(n_frames, win)
        rms = np.sqrt(np.mean(frames * frames, axis=1))
        peak = float(np.max(rms))
        if peak <= 1e-5:
            return s_idx, e_idx
        thresh = max(0.004, peak * 0.08)
        active = np.where(rms >= thresh)[0]
        if len(active) == 0:
            return s_idx, e_idx
        pad_frames = 3  # 60ms gentle pad
        f0 = max(0, int(active[0]) - pad_frames)
        f1 = min(n_frames, int(active[-1]) + 1 + pad_frames)
        new_s = s_idx + f0 * win
        new_e = min(e_idx, s_idx + f1 * win)
        if new_e - new_s >= 800:
            return new_s, new_e
        return s_idx, e_idx

    @staticmethod
    def _slice_speech_segments(audio_array: np.ndarray) -> List[Tuple[int, int]]:
        """Slice 16kHz audio into speech intervals using Silero VAD (bundled with faster-whisper)."""
        try:
            from faster_whisper.vad import VadOptions, get_speech_timestamps  # type: ignore
            vad_opts = VadOptions(
                threshold=0.18,
                min_speech_duration_ms=120,
                min_silence_duration_ms=220,
                speech_pad_ms=100,
                max_speech_duration_s=6.0,
            )
            stamps = get_speech_timestamps(audio_array, vad_options=vad_opts, sampling_rate=16000)
            if stamps:
                return [(int(s["start"]), int(s["end"])) for s in stamps]
        except Exception as exc:
            logger.debug("Silero VAD slicing fallback: %s", exc)

        # Fallback: 10s chunks
        sr = 16000
        step = 10 * sr
        n = len(audio_array)
        return [(i, min(n, i + step)) for i in range(0, n, step)]

    def _transcribe_sensevoice(
        self,
        audio_array: np.ndarray,
        source_lang: str,
        time_offset: float,
        chunk_duration: float,
        progress_callback: Optional[Callable[[float], None]] = None,
        status_callback: Optional[Callable[[str], None]] = None,
    ) -> dict:
        sv_lang = self._normalize_sensevoice_lang(source_lang)
        recognizer = self._load_sensevoice(sv_lang, status_callback=status_callback)

        if status_callback:
            logger.info("Captioning (SenseVoice Fast Offline)")
            status_callback("Generating subtitles...")

        t0 = time.perf_counter()
        slices = self._slice_speech_segments(audio_array)
        total = max(1, len(slices))
        segments: List[SubtitleSegment] = []

        batch_items = []
        for s_idx, e_idx in slices:
            seg_audio = audio_array[s_idx:e_idx]
            if len(seg_audio) < 800:
                continue
            stream = recognizer.create_stream()
            stream.accept_waveform(16000, seg_audio)
            batch_items.append((s_idx, e_idx, stream))

        if batch_items:
            # Decode in batches of 16 for maximum speed + live progress updates
            bs = 32
            for start_b in range(0, len(batch_items), bs):
                chunk_items = batch_items[start_b:start_b + bs]
                streams = [it[2] for it in chunk_items]
                if hasattr(recognizer, "decode_streams"):
                    recognizer.decode_streams(streams)
                else:
                    for st in streams:
                        recognizer.decode_stream(st)
                for s_idx, e_idx, st in chunk_items:
                    raw_txt = (st.result.text or "").strip()
                    clean_txt = _SV_TAG_RE.sub("", raw_txt).strip()
                    ts_s, ts_e = self._trim_slice_bounds(audio_array, s_idx, e_idx)
                    s_sec = round(ts_s / 16000.0 + time_offset, 3)
                    e_sec = round(max(ts_e / 16000.0, ts_s / 16000.0 + 0.15) + time_offset, 3)
                    segments.append(
                        SubtitleSegment(
                            index=len(segments) + 1,
                            start=s_sec,
                            end=e_sec,
                            text=clean_txt if clean_txt else "\u200b",
                        )
                    )
                if progress_callback:
                    progress_callback(min(0.99, (start_b + len(chunk_items)) / max(1, len(batch_items))))

        elapsed = max(0.01, time.perf_counter() - t0)
        dur = chunk_duration if chunk_duration > 0 else len(audio_array) / 16000.0
        rtf = round(dur / elapsed, 2) if dur > 0 else 0.0
        return {
            "segments": segments,
            "detected_language": sv_lang if sv_lang != "auto" else "auto",
            "model_used": "sensevoice-int8",
            "device_used": "onnx-cpu",
            "compute_type_used": "int8",
            "realtime_factor": rtf,
        }

    def _transcribe_groq(
        self,
        audio_path: Path,
        source_lang: str,
        time_offset: float,
        chunk_duration: float,
        groq_model: str,
        progress_callback: Optional[Callable[[float], None]] = None,
        status_callback: Optional[Callable[[str], None]] = None,
    ) -> dict:
        import requests
        raw_keys = (self.settings.groq_api_keys or "").strip()
        keys = [k.strip() for k in raw_keys.replace("\n", ",").split(",") if k.strip()]
        if not keys:
            raise RuntimeError("Groq API key not configured. Add a free gsk_ key in Settings.")
        if status_callback:
            status_callback(f"Groq Cloud ({groq_model})...")
        if progress_callback:
            progress_callback(0.15)
        t0 = time.perf_counter()
        lang_arg = self._normalize_asr_lang(source_lang)

        with self._rr_lock:
            start_idx = self._rr_counter % len(keys)
            self._rr_counter += 1

        last_exc: Optional[Exception] = None
        data = None
        for offset in range(len(keys)):
            api_key = keys[(start_idx + offset) % len(keys)]
            try:
                with open(audio_path, "rb") as af:
                    files = {"file": (audio_path.name, af, "audio/wav")}
                    form = {
                        "model": groq_model,
                        "response_format": "verbose_json",
                        "temperature": "0",
                    }
                    if lang_arg:
                        form["language"] = lang_arg
                    resp = requests.post(
                        "https://api.groq.com/openai/v1/audio/transcriptions",
                        headers={"Authorization": f"Bearer {api_key}"},
                        files=files,
                        data=form,
                        timeout=120,
                    )
                if resp.status_code == 429 and offset < len(keys) - 1:
                    logger.warning("Groq key hit 429 — rotating to next key...")
                    last_exc = RuntimeError("Groq rate limit (429)")
                    continue
                if resp.status_code >= 400:
                    raise RuntimeError(f"Groq HTTP {resp.status_code}: {resp.text[:160]}")
                data = resp.json()
                last_exc = None
                break
            except Exception as exc:
                last_exc = exc
                logger.warning("Groq key attempt %d failed: %s", offset + 1, exc)
        if data is None:
            raise last_exc or RuntimeError("Groq transcription failed.")

        raw_segs = data.get("segments") or []
        segments: List[SubtitleSegment] = []
        for idx, s in enumerate(raw_segs, start=1):
            txt = (s.get("text") or "").strip()
            if not txt:
                continue
            st = float(s.get("start", 0.0) or 0.0)
            et = float(s.get("end", st + 0.5) or (st + 0.5))
            segments.append(
                SubtitleSegment(
                    index=idx,
                    start=round(st + time_offset, 3),
                    end=round(max(et, st + 0.15) + time_offset, 3),
                    text=txt,
                )
            )
        if not segments and (data.get("text") or "").strip():
            dur_val = chunk_duration if chunk_duration > 0 else float(data.get("duration") or 5.0)
            segments.append(
                SubtitleSegment(
                    index=1,
                    start=round(time_offset, 3),
                    end=round(time_offset + max(0.5, dur_val), 3),
                    text=data["text"].strip(),
                )
            )
        if progress_callback:
            progress_callback(1.0)
        elapsed = max(0.01, time.perf_counter() - t0)
        dur = chunk_duration if chunk_duration > 0 else float(data.get("duration") or 0.0)
        return {
            "segments": segments,
            "detected_language": data.get("language") or lang_arg or "auto",
            "model_used": f"groq-{groq_model}",
            "device_used": "cloud",
            "compute_type_used": "lpu",
            "elapsed_sec": round(elapsed, 2),
            "realtime_factor": round(dur / elapsed, 2) if dur > 0 else 0.0,
            "rtf": round(dur / elapsed, 2) if dur > 0 else 0.0,
        }

    def _transcribe_deepgram(
        self,
        audio_path: Path,
        source_lang: str,
        time_offset: float,
        chunk_duration: float,
        dg_model: str = "nova-3",
        progress_callback: Optional[Callable[[float], None]] = None,
        status_callback: Optional[Callable[[str], None]] = None,
    ) -> dict:
        api_key = (self.settings.deepgram_api_key or "").strip()
        if not api_key:
            raise RuntimeError("Deepgram API Key not set in Settings")

        if status_callback:
            logger.info("Captioning (Deepgram %s Cloud)", dg_model.upper())
            status_callback("Generating subtitles...")
        if progress_callback:
            progress_callback(0.25)

        params = {
            "model": dg_model,
            "smart_format": "true",
            "utterances": "true",
            "punctuate": "true",
        }
        norm_lang = self._normalize_asr_lang(source_lang)
        if norm_lang:
            params["language"] = norm_lang
        else:
            params["detect_language"] = "true"

        sess = getattr(self._local, "dg_session", None)
        if sess is None:
            sess = requests.Session()
            sess.mount("https://", HTTPAdapter(pool_connections=12, pool_maxsize=12))
            self._local.dg_session = sess

        t0 = time.perf_counter()
        with audio_path.open("rb") as f:
            resp = sess.post(
                "https://api.deepgram.com/v1/listen",
                params=params,
                headers={
                    "Authorization": f"Token {api_key}",
                    "Content-Type": "audio/wav",
                },
                data=f.read(),
                timeout=120,
            )
        resp.raise_for_status()
        data = resp.json()

        segments: List[SubtitleSegment] = []
        utterances = (data.get("results") or {}).get("utterances") or []
        for idx, utt in enumerate(utterances, start=1):
            txt = (utt.get("transcript") or "").strip()
            if not txt:
                continue
            s_sec = round(float(utt.get("start", 0.0)) + time_offset, 3)
            e_sec = round(max(float(utt.get("end", 0.0)), float(utt.get("start", 0.0)) + 0.15) + time_offset, 3)
            segments.append(SubtitleSegment(index=idx, start=s_sec, end=e_sec, text=txt))

        if progress_callback:
            progress_callback(0.99)

        elapsed = max(0.01, time.perf_counter() - t0)
        rtf = round(chunk_duration / elapsed, 2) if chunk_duration > 0 else 0.0
        detected = "auto"
        chans = (data.get("results") or {}).get("channels") or []
        if chans:
            detected = chans[0].get("detected_language") or detected

        return {
            "segments": segments,
            "detected_language": detected,
            "model_used": f"deepgram-{dg_model}",
            "device_used": "cloud",
            "compute_type_used": "api",
            "realtime_factor": rtf,
        }

    def transcribe_chunk(
        self,
        audio_path: Path,
        source_lang: str = "auto",
        time_offset: float = 0.0,
        chunk_duration: float = 0.0,
        progress_callback: Optional[Callable[[float], None]] = None,
        status_callback: Optional[Callable[[str], None]] = None,
    ) -> dict:
        engine_choice = (self.settings.asr_engine or "sensevoice").lower()

        # 0. All 4 Engines (Auto Rotate & Safe): safely distribute across Cloud + CPU + GPU without overloading 8GB RAM
        if engine_choice == "auto_all":
            has_dg = bool((self.settings.deepgram_api_key or "").strip())
            has_groq = bool((self.settings.groq_api_keys or "").strip())
            snap = self.hardware.get_snapshot(
                ram_soft_limit=self.settings.ram_soft_limit_pct,
                ram_hard_limit=self.settings.ram_hard_limit_pct,
                vram_soft_limit=self.settings.vram_soft_limit_pct,
                vram_hard_limit=self.settings.vram_hard_limit_pct,
            )
            with self._rr_lock:
                idx = self._rr_counter
                self._rr_counter += 1

            pool = []
            if has_groq:
                pool.extend(["groq_whisper_turbo", "groq_whisper_v3"])
            if has_dg:
                pool.extend(["deepgram_nova3", "deepgram_nova2"])
            pool.append("sensevoice")
            # Keep slow local Whisper OUT of auto_all rotation so batch runs stay ultra-fast!
            engine_choice = pool[idx % len(pool)]

        # 0.5 Groq Cloud Whisper (Free Forever LPU — Ultra Fast)
        if engine_choice in ("groq_whisper_turbo", "groq_whisper_v3"):
            gm = "whisper-large-v3-turbo" if engine_choice == "groq_whisper_turbo" else "whisper-large-v3"
            try:
                return self._transcribe_groq(
                    audio_path=audio_path,
                    source_lang=source_lang,
                    time_offset=time_offset,
                    chunk_duration=chunk_duration,
                    groq_model=gm,
                    progress_callback=progress_callback,
                    status_callback=status_callback,
                )
            except Exception as g_exc:
                logger.warning("Groq failed (%s), falling back...", g_exc)
                engine_choice = "deepgram_nova3" if (self.settings.deepgram_api_key or "").strip() else "sensevoice"

        # 1. Deepgram Nova-3 / Nova-2 (Cloud - Fast, runs in full parallel across workers)
        if engine_choice in ("deepgram_nova3", "deepgram_nova2"):
            dg_model = "nova-3" if engine_choice == "deepgram_nova3" else "nova-2"
            try:
                return self._transcribe_deepgram(
                    audio_path=audio_path,
                    source_lang=source_lang,
                    time_offset=time_offset,
                    chunk_duration=chunk_duration,
                    dg_model=dg_model,
                    progress_callback=progress_callback,
                    status_callback=status_callback,
                )
            except Exception as dg_exc:
                logger.warning("Deepgram failed (%s), falling back to SenseVoice/Whisper...", dg_exc)
                engine_choice = "sensevoice"

        audio_array = _load_wav_as_float32(audio_path)

        # 2. SenseVoice (Fast Offline - Free, Default) — own lock so it can run alongside GPU Whisper!
        if engine_choice == "sensevoice":
            try:
                with self._sv_lock:
                    return self._transcribe_sensevoice(
                        audio_array=audio_array,
                        source_lang=source_lang,
                        time_offset=time_offset,
                        chunk_duration=chunk_duration,
                        progress_callback=progress_callback,
                        status_callback=status_callback,
                    )
            except Exception as sv_exc:
                logger.warning("SenseVoice failed (%s), falling back to Whisper (Local)...", sv_exc)

        if status_callback and self._whisper_lock.locked():
            status_callback("Waiting in queue...")
        with self._whisper_lock:
            # 3. Whisper (Local - Free)
            model_size, device, compute_type = self._resolve_target_profile()
            start_idx = MODEL_CASCADE.index(model_size) if model_size in MODEL_CASCADE else 0
            attempts: List[Tuple[str, str, str]] = []
            for m in MODEL_CASCADE[start_idx:]:
                attempts.append((m, device, compute_type))
            if device == "cuda":
                attempts.append(("base", "cpu", "int8"))
                attempts.append(("tiny", "cpu", "int8"))

            vad_opts = {
                "threshold": 0.18,
                "min_speech_duration_ms": 120,
                "min_silence_duration_ms": 220,
                "speech_pad_ms": 100,
            }

            last_err: Optional[Exception] = None
            for m_size, dev, c_type in attempts:
                try:
                    snap = self.hardware.get_snapshot(
                        ram_soft_limit=self.settings.ram_soft_limit_pct,
                        ram_hard_limit=self.settings.ram_hard_limit_pct,
                        vram_soft_limit=self.settings.vram_soft_limit_pct,
                        vram_hard_limit=self.settings.vram_hard_limit_pct,
                    )
                    beam_size = 1 if (dev == "cpu" or self.settings.preferred_model == "auto") else max(1, min(2, int(self.settings.beam_size)))
                    if snap.pressure_level != "ok":
                        beam_size = 1

                    if status_callback and self._loaded_key != (m_size, dev, c_type):
                        logger.info("Loading Whisper (%s on %s)...", m_size, dev.upper())
                        status_callback("Preparing...")
                    model = self._load_model(m_size, dev, c_type)
                    lang_arg = self._normalize_asr_lang(source_lang)

                    if status_callback:
                        logger.info("Captioning (Whisper %s • %s)", dev.upper(), m_size)
                        status_callback("Generating subtitles...")

                    t0 = time.perf_counter()
                    used_batched = False
                    if False and dev == "cuda":
                        try:
                            from faster_whisper import BatchedInferencePipeline  # type: ignore
                            if self._batched_model is None:
                                self._batched_model = BatchedInferencePipeline(model=model)
                            raw_segments, info = self._batched_model.transcribe(
                                audio_array,
                                batch_size=16,
                                beam_size=beam_size,
                                language=lang_arg,
                                vad_filter=self.settings.vad_filter,
                                vad_parameters=vad_opts if self.settings.vad_filter else None,
                                word_timestamps=False,
                            )
                            used_batched = True
                        except Exception as b_exc:
                            logger.debug("BatchedInferencePipeline fallback: %s", b_exc)

                    tx_attempts = [(m_size, dev, c_type)]
                    if dev != "cpu":
                        tx_attempts.append((m_size, "cpu", "int8"))
                    if m_size != "tiny":
                        tx_attempts.append(("tiny", "cpu", "int8"))

                    last_tx_exc: Optional[Exception] = None
                    segments: List[SubtitleSegment] = []
                    info = None
                    for attempt_i, (a_m, a_d, a_c) in enumerate(tx_attempts):
                        try:
                            if attempt_i > 0:
                                if a_d == "cpu": self._forced_cpu = True
                                logger.warning("Whisper transcribe retry on %s/%s/%s after error: %s", a_m, a_d, a_c, last_tx_exc)
                                self._model = None
                                self._loaded_key = None
                                self.hardware.release_memory()
                                model = self._load_model(a_m, a_d, a_c)
                                m_size, dev, c_type = a_m, a_d, a_c
                            raw_segments, info = model.transcribe(
                                audio_array,
                                beam_size=beam_size,
                                best_of=1,
                                language=lang_arg,
                                vad_filter=self.settings.vad_filter,
                                vad_parameters=vad_opts if self.settings.vad_filter else None,
                                word_timestamps=False,
                                condition_on_previous_text=False,
                            )
                            dur_est = chunk_duration if chunk_duration > 0 else float(getattr(info, "duration", 0.0) or 0.0)
                            last_cb_t = 0.0
                            segments = []
                            for i, seg in enumerate(raw_segments, start=1):
                                text = (seg.text or "").strip()
                                if not text:
                                    continue
                                s_time = float(seg.start)
                                e_time = float(seg.end)
                                segments.append(
                                    SubtitleSegment(
                                        index=i,
                                        start=round(s_time + time_offset, 3),
                                        end=round(max(e_time, s_time + 0.15) + time_offset, 3),
                                        text=text,
                                    )
                                )
                                if progress_callback and dur_est > 0:
                                    now_t = time.perf_counter()
                                    if now_t - last_cb_t >= 0.35:
                                        last_cb_t = now_t
                                        progress_callback(min(0.99, max(0.0, float(e_time) / dur_est)))
                            last_tx_exc = None
                            break
                        except Exception as tx_exc:
                            last_tx_exc = tx_exc
                            if attempt_i == len(tx_attempts) - 1:
                                raise

                    elapsed = max(0.01, time.perf_counter() - t0)
                    dur = chunk_duration if chunk_duration > 0 else float(getattr(info, "duration", 0.0) or 0.0)
                    rtf = round(dur / elapsed, 2) if dur > 0 else 0.0

                    return {
                        "segments": segments,
                        "detected_language": getattr(info, "language", lang_arg or "unknown"),
                        "model_used": m_size,
                        "device_used": dev,
                        "compute_type_used": c_type,
                        "realtime_factor": rtf,
                    }
                except Exception as exc:
                    last_err = exc
                    logger.warning(
                        "ASR failed with model=%s device=%s compute=%s: %s. Falling back...",
                        m_size,
                        dev,
                        c_type,
                        exc,
                    )
                    self._model = None
                    self._loaded_key = None
                    self.hardware.release_memory()

            raise RuntimeError(f"All ASR fallback attempts failed: {last_err}")
