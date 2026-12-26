from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger("ai_subtitle_studio.vocal_remover")
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _find_ffmpeg() -> str:
    b = shutil.which("ffmpeg")
    if b:
        return b
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def _extract_wav_16k_or_44k(ffmpeg: str, src: str, out_wav: str, sr: int = 44100, channels: int = 2) -> None:
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        src,
        "-vn",
        "-ac",
        str(channels),
        "-ar",
        str(sr),
        "-c:a",
        "pcm_s16le",
        out_wav,
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, creationflags=NO_WINDOW)


def _to_mp3(ffmpeg: str, src: str, out_mp3: str, bitrate: str = "192k") -> None:
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        src,
        "-vn",
        "-c:a",
        "libmp3lame",
        "-b:a",
        bitrate,
        out_mp3,
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, creationflags=NO_WINDOW)


def _mix_two_to_mp3(ffmpeg: str, a_path: str, b_path: str, out_mp3: str, bitrate: str = "192k") -> None:
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        a_path,
        "-i",
        b_path,
        "-filter_complex",
        "[0:a][1:a]amix=inputs=2:duration=longest:normalize=0[outa]",
        "-map",
        "[outa]",
        "-c:a",
        "libmp3lame",
        "-b:a",
        bitrate,
        out_mp3,
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, creationflags=NO_WINDOW)


def _apply_silero_vad_mask(orig_wav: str, inst_wav: str, out_wav: str, pad_sec: float = 0.12) -> bool:
    """Keep original audio (full SFX/ambience) during non-speech, swap in UVR instrumental ONLY where Silero VAD detects speech."""
    try:
        import numpy as np  # type: ignore
        import soundfile as sf  # type: ignore
        from faster_whisper.vad import VadOptions, get_speech_timestamps  # type: ignore
    except Exception as exc:
        logger.warning("Silero VAD mask skipped (missing dependency): %s", exc)
        return False

    try:
        # Read 16kHz mono for Silero VAD detection
        ffmpeg = _find_ffmpeg()
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            vad_wav = tf.name
        try:
            _extract_wav_16k_or_44k(ffmpeg, orig_wav, vad_wav, sr=16000, channels=1)
            audio_16k, _ = sf.read(vad_wav, dtype="float32")
            if audio_16k.ndim > 1:
                audio_16k = audio_16k.mean(axis=1)
            ts_list = get_speech_timestamps(
                audio_16k,
                VadOptions(min_speech_duration_ms=150, min_silence_duration_ms=220, speech_pad_ms=int(pad_sec * 1000)),
                sampling_rate=16000,
            )
        finally:
            if os.path.exists(vad_wav):
                try:
                    os.unlink(vad_wav)
                except Exception:
                    pass

        orig_data, sr = sf.read(orig_wav, dtype="float32", always_2d=True)
        inst_data, inst_sr = sf.read(inst_wav, dtype="float32", always_2d=True)
        if inst_sr != sr or inst_data.shape[1] != orig_data.shape[1]:
            return False

        n = min(len(orig_data), len(inst_data))
        out = orig_data[:n].copy()
        inst = inst_data[:n]
        fade = max(1, int(0.025 * sr))  # 25ms smooth crossfade

        for ts in ts_list:
            s_idx = max(0, int((ts["start"] / 16000.0) * sr))
            e_idx = min(n, int((ts["end"] / 16000.0) * sr))
            if e_idx <= s_idx:
                continue
            seg_len = e_idx - s_idx
            alpha = np.ones((seg_len, 1), dtype="float32")
            f_len = min(fade, seg_len // 2)
            if f_len > 1:
                ramp = np.linspace(0.0, 1.0, f_len, dtype="float32")[:, None]
                alpha[:f_len] = ramp
                alpha[-f_len:] = ramp[::-1]
            out[s_idx:e_idx] = out[s_idx:e_idx] * (1.0 - alpha) + inst[s_idx:e_idx] * alpha

        sf.write(out_wav, out, sr, subtype="PCM_16")
        return True
    except Exception as exc:
        logger.warning("Silero VAD mask failed, falling back to full UVR instrumental: %s", exc)
        return False


class VocalRemoverManager:
    """Thread-safe Vocal Remover supporting UVR-MDX-NET Voc_FT (+ Silero VAD) & MVSEP DnR v3 (3-stem)."""

    def __init__(self, outputs_dir: Path) -> None:
        self.outputs_dir = outputs_dir
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self.state: dict = {
            "running": False,
            "pct": 0,
            "msg": "Ready",
            "ok": None,
            "outputs": [],
            "failed": 0,
        }

    def get_status(self) -> dict:
        with self._lock:
            return dict(self.state)

    def cancel(self) -> dict:
        self._cancel.set()
        with self._lock:
            if self.state.get("running"):
                self.state["msg"] = "Stopping vocal removal..."
        return {"ok": True}

    def start_separation(self, jobs: List[dict], cfg: dict) -> dict:
        with self._lock:
            if self.state.get("running"):
                return {"ok": False, "error": "Vocal removal is already running."}
            valid = [j for j in jobs if j.get("input_path") and os.path.exists(j["input_path"])]
            if not valid:
                return {"ok": False, "error": "No valid media files found in queue."}
            engine = str(cfg.get("engine") or "uvr_mdx_voc_ft")
            mvsep_token = str(cfg.get("mvsep_token") or "").strip()
            if engine == "mvsep_dnr_v3" and not mvsep_token:
                return {"ok": False, "error": "Please enter your MVSEP API Token for DnR v3 (mvsep.com)."}
            self._cancel.clear()
            self.state = {
                "running": True,
                "pct": 2,
                "msg": f"Preparing {len(valid)} file(s)...",
                "ok": None,
                "outputs": [],
                "failed": 0,
            }

        def _run_uvr(ffmpeg: str, src_path: str, out_dir: Path, stem: str, use_vad: bool, tmpdir: str) -> Dict[str, Path]:
            try:
                from audio_separator.separator import Separator  # type: ignore
            except Exception:
                raise RuntimeError(
                    "audio-separator is not installed. Run: pip install audio-separator[cpu] (or [gpu])"
                )
            orig_wav = os.path.join(tmpdir, "orig.wav")
            _extract_wav_16k_or_44k(ffmpeg, src_path, orig_wav, sr=44100, channels=2)
            sep_dir = os.path.join(tmpdir, "sep")
            os.makedirs(sep_dir, exist_ok=True)

            sep = Separator(output_dir=sep_dir, output_format="WAV")
            sep.load_model(model_filename="UVR-MDX-NET-Voc_FT.onnx")
            produced = sep.separate(orig_wav)

            voc_wav = None
            inst_wav = None
            for f in produced:
                fp = f if os.path.isabs(f) else os.path.join(sep_dir, f)
                low = os.path.basename(fp).lower()
                if "vocal" in low:
                    voc_wav = fp
                elif "instrumental" in low or "no_vocal" in low or "other" in low:
                    inst_wav = fp
            if not inst_wav and produced:
                inst_wav = produced[0] if os.path.isabs(produced[0]) else os.path.join(sep_dir, produced[0])
            if not inst_wav or not os.path.exists(inst_wav):
                raise RuntimeError("UVR-MDX-NET Voc_FT did not produce an instrumental stem.")

            final_inst_wav = inst_wav
            if use_vad:
                masked_wav = os.path.join(tmpdir, "masked_no_voice.wav")
                if _apply_silero_vad_mask(orig_wav, inst_wav, masked_wav):
                    final_inst_wav = masked_wav

            saved: Dict[str, Path] = {}
            no_voice_mp3 = out_dir / f"{stem}_no_voice.mp3"
            _to_mp3(ffmpeg, final_inst_wav, str(no_voice_mp3))
            saved["no_voice"] = no_voice_mp3

            if voc_wav and os.path.exists(voc_wav):
                voc_mp3 = out_dir / f"{stem}_vocals.mp3"
                _to_mp3(ffmpeg, voc_wav, str(voc_mp3))
                saved["vocals"] = voc_mp3
            return saved

        def _run_mvsep_dnr(ffmpeg: str, src_path: str, out_dir: Path, stem: str, token: str, tmpdir: str) -> Dict[str, Path]:
            import requests  # type: ignore

            in_mp3 = os.path.join(tmpdir, f"{stem}.mp3")
            _to_mp3(ffmpeg, src_path, in_mp3, bitrate="192k")

            # MVSEP DnR v3 (3-stem: Music, SFX, Speech/Dialog) — sep_type=28 is DnR v3 on mvsep.com
            with open(in_mp3, "rb") as fh:
                resp = requests.post(
                    "https://mvsep.com/api/separation/create",
                    data={"api_token": token, "sep_type": "28", "output_format": "1"},
                    files={"audiofile": (f"{stem}.mp3", fh, "audio/mpeg")},
                    timeout=120,
                )
            if resp.status_code != 200:
                raise RuntimeError(f"MVSEP API error ({resp.status_code})")
            payload = resp.json()
            if not payload.get("success"):
                raise RuntimeError(str(payload.get("data") or payload.get("message") or "MVSEP upload rejected"))
            task_hash = payload.get("data", {}).get("hash")
            if not task_hash:
                raise RuntimeError("MVSEP did not return a job hash.")

            files_info = None
            for _ in range(120):
                if self._cancel.is_set():
                    return {}
                time.sleep(3.0)
                st_resp = requests.get(
                    "https://mvsep.com/api/separation/get",
                    params={"hash": task_hash, "api_token": token},
                    timeout=30,
                )
                if st_resp.status_code != 200:
                    continue
                st_json = st_resp.json()
                status = str(st_json.get("status") or "").lower()
                if status == "done":
                    files_info = st_json.get("data", {}).get("files", [])
                    break
                if status in ("failed", "error"):
                    raise RuntimeError("MVSEP DnR v3 separation failed on server.")
            if not files_info:
                raise RuntimeError("MVSEP DnR v3 timed out waiting for result.")

            saved: Dict[str, Path] = {}
            dl_map: Dict[str, str] = {}
            for item in files_info:
                url = item.get("url")
                lbl = str(item.get("type") or item.get("download") or "").lower()
                if not url:
                    continue
                if "music" in lbl:
                    kind = "music"
                elif "sfx" in lbl or "effect" in lbl:
                    kind = "sfx"
                elif "speech" in lbl or "dialog" in lbl or "vocal" in lbl:
                    kind = "speech"
                else:
                    continue
                dl_path = os.path.join(tmpdir, f"{kind}.mp3")
                r = requests.get(url, timeout=120)
                r.raise_for_status()
                Path(dl_path).write_bytes(r.content)
                dl_map[kind] = dl_path
                final_p = out_dir / f"{stem}_{kind}.mp3"
                _to_mp3(ffmpeg, dl_path, str(final_p))
                saved[kind] = final_p

            # Merge Music + SFX into a clean no_voice.mp3 ready for AI Khmer Voice!
            if "music" in dl_map and "sfx" in dl_map:
                nv = out_dir / f"{stem}_no_voice.mp3"
                _mix_two_to_mp3(ffmpeg, dl_map["music"], dl_map["sfx"], str(nv))
                saved["no_voice"] = nv
            elif "music" in saved:
                nv = out_dir / f"{stem}_no_voice.mp3"
                shutil.copyfile(saved["music"], nv)
                saved["no_voice"] = nv
            elif "sfx" in saved:
                nv = out_dir / f"{stem}_no_voice.mp3"
                shutil.copyfile(saved["sfx"], nv)
                saved["no_voice"] = nv
            return saved

        def _worker() -> None:
            ffmpeg = _find_ffmpeg()
            engine = str(cfg.get("engine") or "uvr_mdx_voc_ft")
            use_vad = bool(cfg.get("use_silero_vad", True))
            mvsep_token = str(cfg.get("mvsep_token") or "").strip()
            total = len(valid)
            outputs: List[dict] = []
            failed = 0
            last_err = ""

            try:
                for idx, job in enumerate(valid):
                    if self._cancel.is_set():
                        break
                    jid = job["id"]
                    stem = Path(job["filename"]).stem
                    out_dir = self.outputs_dir / jid
                    out_dir.mkdir(parents=True, exist_ok=True)
                    label = "MVSEP DnR v3" if engine == "mvsep_dnr_v3" else "UVR-MDX-NET Voc_FT"
                    with self._lock:
                        self.state["msg"] = f"Removing voice ({idx + 1}/{total}): {stem} [{label}]"
                        self.state["pct"] = max(3, int((idx / total) * 95))

                    with tempfile.TemporaryDirectory() as tmpdir:
                        try:
                            if engine == "mvsep_dnr_v3":
                                saved = _run_mvsep_dnr(ffmpeg, job["input_path"], out_dir, stem, mvsep_token, tmpdir)
                            else:
                                saved = _run_uvr(ffmpeg, job["input_path"], out_dir, stem, use_vad, tmpdir)
                            if self._cancel.is_set():
                                break
                            if saved:
                                stems_out = [
                                    {
                                        "kind": k,
                                        "name": p.name,
                                        "url": f"/api/vocal/download/{jid}/{k}?t={uuid.uuid4().hex[:6]}",
                                    }
                                    for k, p in saved.items()
                                ]
                                outputs.append({"job_id": jid, "filename": job["filename"], "stems": stems_out})
                            else:
                                failed += 1
                        except Exception as exc:
                            failed += 1
                            last_err = str(exc)
                            logger.warning("Vocal removal failed on %s: %s", stem, exc)

                with self._lock:
                    if self._cancel.is_set():
                        self.state = {
                            "running": False,
                            "pct": self.state.get("pct", 0),
                            "msg": f"Stopped by user ({len(outputs)}/{total} done).",
                            "ok": False,
                            "outputs": outputs,
                            "failed": failed,
                        }
                    elif not outputs:
                        self.state = {
                            "running": False,
                            "pct": 0,
                            "msg": last_err or "Vocal removal failed.",
                            "ok": False,
                            "outputs": [],
                            "failed": failed,
                        }
                    else:
                        self.state = {
                            "running": False,
                            "pct": 100,
                            "msg": f"Done! Separated {len(outputs)}/{total} file(s) to MP3.",
                            "ok": True,
                            "outputs": outputs,
                            "failed": failed,
                        }
            except Exception as exc:
                logger.exception("Vocal removal error: %s", exc)
                with self._lock:
                    self.state = {
                        "running": False,
                        "pct": 0,
                        "msg": f"Error: {exc}",
                        "ok": False,
                        "outputs": outputs,
                        "failed": failed,
                    }

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True, "count": len(valid)}
