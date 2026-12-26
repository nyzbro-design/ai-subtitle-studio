from __future__ import annotations

import json
import logging
import queue
import shutil
import threading
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .aligner import WhisperXAligner
from .asr import ASREngine
from .config import OUTPUTS_DIR, TEMP_DIR, EngineSettings
from .exporter import VideoExporter
from .hardware import HardwareMonitor
from .srt_utils import SubtitleSegment, write_srt_file
from .state_store import StateStore
from .translator import CloudTranslator

logger = logging.getLogger("ai_subtitle_studio.queue")


class BatchQueueManager:
    """
    Background queue processing ONE file at a time in strict order.
    Supports TWO separate operations:
    1. Auto Caption (faster-whisper ASR -> source SRT)
    2. Auto Translation (Google Cloud Translation API -> translated SRT)
    """

    def __init__(
        self,
        store: StateStore,
        hardware: HardwareMonitor,
        settings: EngineSettings,
        asr: ASREngine,
        aligner: WhisperXAligner,
        translator: CloudTranslator,
        exporter: VideoExporter,
    ) -> None:
        self.store = store
        self.hardware = hardware
        self.settings = settings
        self.asr = asr
        self.aligner = aligner
        self.translator = translator
        self.exporter = exporter

        self._queue: queue.Queue[Tuple[str, str]] = queue.Queue()  # (task_type: 'caption'|'translate', job_id)
        self._cancel_flags: Dict[str, threading.Event] = {}
        self._stop_event = threading.Event()
        self._paused = threading.Event()
        self._paused_jobs: Dict[str, threading.Event] = {}
        self._job_task_type: Dict[str, str] = {}
        self._auto_chain_translate = False
        self._chain_lock = threading.Lock()
        self._num_workers = 3
        self._workers = []
        for idx in range(self._num_workers):
            t = threading.Thread(target=self._worker_loop, name=f"worker-{idx+1}", daemon=True)
            t.start()
            self._workers.append(t)

    def enqueue_file(
        self,
        filename: str,
        input_path: Path,
        source_lang: str = "auto",
        target_lang: str = "km",
    ) -> dict:
        job_id = uuid.uuid4().hex[:12]
        size_bytes = input_path.stat().st_size if input_path.exists() else 0
        duration = self.exporter.probe_duration(input_path)
        job = {
            "id": job_id,
            "filename": filename,
            "input_path": str(input_path),
            "file_size_bytes": size_bytes,
            "duration_sec": round(duration, 2),
            "source_lang": source_lang,
            "target_lang": target_lang,
            "status": "queued",
            "progress": 0.0,
            "stage": "Ready",
        }
        self.store.create_job(job)
        self._cancel_flags[job_id] = threading.Event()
        return self.store.get_job(job_id)  # type: ignore

    def start_auto_caption(self, source_lang: Optional[str] = None) -> int:
        """Queue uncaptioned files for Auto Caption; if all are already done, re-run them with the new Server/Engine."""
        self._auto_chain_translate = bool(getattr(self.settings, "auto_translate_after_caption", True))
        all_jobs = self.store.list_jobs()
        targets = [j for j in all_jobs if j["status"] in ("queued", "failed", "cancelled")]
        if not targets:
            # Allow re-running Auto Caption seamlessly when user switches Server/Engine without deleting files
            targets = [j for j in all_jobs if j["status"] in ("captioned", "completed", "paused")]
        count = 0
        for job in targets:
            jid = job["id"]
            self._cancel_flags[jid] = threading.Event()
            self._paused_jobs[jid] = threading.Event()
            self._job_task_type[jid] = "caption"
            updates = {"status": "waiting_caption", "stage": "Waiting for Auto Caption", "progress": 0.0, "error": ""}
            if source_lang:
                updates["source_lang"] = source_lang
            self.store.update_job(jid, **updates)
            self._queue.put(("caption", jid))
            count += 1
        return count

    def start_auto_translation(self, target_lang: Optional[str] = None) -> int:
        """Queue all captioned (or completed) files in strict order_index order for Auto Translation."""
        count = 0
        for job in self.store.list_jobs():
            if job["status"] in ("processing", "waiting_caption", "waiting_translate"):
                continue
            if job.get("segments") and job["status"] in ("captioned", "completed", "failed", "cancelled", "paused"):
                jid = job["id"]
                self._cancel_flags[jid] = threading.Event()
                self._paused_jobs[jid] = threading.Event()
                self._job_task_type[jid] = "translate"
                updates = {"status": "waiting_translate", "stage": "Waiting for Translation", "progress": 10.0, "error": ""}
                if target_lang:
                    updates["target_lang"] = target_lang
                self.store.update_job(jid, **updates)
                self._queue.put(("translate", jid))
                count += 1
        return count

    def pause_all(self) -> bool:
        self._paused.set()
        for job in self.store.list_jobs():
            if job["status"] in ("processing", "waiting_caption", "waiting_translate"):
                self.pause_job(job["id"])
        return True

    def resume_all(self) -> bool:
        self._paused.clear()
        for job in self.store.list_jobs():
            if job["status"] == "paused":
                self.resume_job(job["id"])
        return False

    def is_paused(self) -> bool:
        return self._paused.is_set()

    def _is_job_paused(self, job_id: str) -> bool:
        ev = self._paused_jobs.get(job_id)
        return bool(ev and ev.is_set())

    def pause_job(self, job_id: str) -> None:
        ev = self._paused_jobs.setdefault(job_id, threading.Event())
        ev.set()
        job = self.store.get_job(job_id)
        if job and job["status"] in ("processing", "waiting_caption", "waiting_translate"):
            self.store.update_job(job_id, status="paused", stage="Paused")

    def resume_job(self, job_id: str) -> None:
        ev = self._paused_jobs.get(job_id)
        if ev:
            ev.clear()
        job = self.store.get_job(job_id)
        if not job or job["status"] != "paused":
            return
        ttype = self._job_task_type.get(job_id)
        if ttype in ("caption", "translate"):
            # If it was waiting in queue (never started), re-enqueue it; if worker is waiting in _wait_if_paused, it will wake up
            if job.get("progress", 0.0) <= 0.0 or job.get("stage") == "Paused":
                new_status = "waiting_caption" if ttype == "caption" else "waiting_translate"
                self.store.update_job(job_id, status=new_status, stage="Resuming...")
                self._queue.put((ttype, job_id))
            else:
                self.store.update_job(job_id, status="processing", stage="Resuming...")

    def _wait_if_paused(self, job_id: Optional[str] = None, prev_stage: str = "") -> bool:
        """Block while paused globally or per-job; return True if cancelled/stopped while waiting."""
        if not (self._paused.is_set() or (job_id and self._is_job_paused(job_id))):
            return False
        if job_id:
            self.store.update_job(job_id, status="paused", stage="Paused")
        while (self._paused.is_set() or (job_id and self._is_job_paused(job_id))) and not self._stop_event.is_set():
            if job_id and self._is_cancelled(job_id):
                return True
            self._stop_event.wait(0.3)
        if job_id and not self._is_cancelled(job_id):
            self.store.update_job(job_id, status="processing", stage=prev_stage or "Resuming...")
        return self._stop_event.is_set()

    def cancel_job(self, job_id: str) -> None:
        ev = self._cancel_flags.get(job_id)
        if ev:
            ev.set()
        self.store.update_job(job_id, status="cancelled", stage="Cancelled")

    def _is_cancelled(self, job_id: str) -> bool:
        ev = self._cancel_flags.get(job_id)
        return bool(ev and ev.is_set())

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            if self._paused.is_set():
                self._stop_event.wait(0.3)
                continue
            try:
                task_type, job_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue

            try:
                job = self.store.get_job(job_id)
                if not job or job["status"] in ("cancelled", "paused") or self._is_cancelled(job_id) or self._is_job_paused(job_id):
                    continue
                if task_type == "caption":
                    self._run_caption_job(job)
                elif task_type == "translate":
                    self._run_translate_job(job)
            except Exception as exc:
                logger.exception("Error in %s for job %s", task_type, job_id)
                logger.exception("Job %s failed: %s", job_id, exc)
                short_err = (str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__)[:110]
                self.store.update_job(job_id, status="failed", stage="Failed", error=short_err)
            finally:
                try:
                    snap = self.hardware.get_snapshot(
                        ram_soft_limit=self.settings.ram_soft_limit_pct,
                        ram_hard_limit=self.settings.ram_hard_limit_pct,
                        vram_soft_limit=self.settings.vram_soft_limit_pct,
                        vram_hard_limit=self.settings.vram_hard_limit_pct,
                    )
                    if snap.pressure_level != "ok":
                        self.hardware.release_memory()
                except Exception:
                    pass
                self._queue.task_done()

    def _run_caption_job(self, job: dict) -> None:
        job_id = job["id"]
        input_path = Path(job["input_path"])
        stem = Path(job["filename"]).stem
        job_out_dir = OUTPUTS_DIR / job_id
        job_temp_dir = TEMP_DIR / job_id
        job_out_dir.mkdir(parents=True, exist_ok=True)
        job_temp_dir.mkdir(parents=True, exist_ok=True)

        self.store.update_job(job_id, status="processing", stage="Preparing...", progress=5.0)

        chunks = self.exporter.extract_audio_chunks(
            video_path=input_path,
            chunks_dir=job_temp_dir,
            chunk_duration_sec=self.settings.chunk_duration_sec,
            known_duration=float(job.get('duration_sec') or 0.0),
        )
        total_chunks = len(chunks)
        self.store.update_job(job_id, total_chunks=total_chunks)

        checkpoints = self.store.get_chunk_checkpoints(job_id)
        all_segments: List[SubtitleSegment] = []
        detected_lang = job["source_lang"]
        model_used = ""
        device_used = ""
        compute_used = ""
        rtf_samples: List[float] = []

        for chunk_idx, start_off, end_off, wav_path in chunks:
            if self._wait_if_paused(job_id, f"Captioning chunk {chunk_idx + 1}/{total_chunks}"):
                self.store.update_job(job_id, status="cancelled", stage="Cancelled")
                return
            if self._is_cancelled(job_id):
                self.store.update_job(job_id, status="cancelled", stage="Cancelled")
                return

            if not wav_path.exists() and chunk_idx not in checkpoints:
                chunks = self.exporter.extract_audio_chunks(
                    video_path=input_path,
                    chunks_dir=job_temp_dir,
                    chunk_duration_sec=self.settings.chunk_duration_sec,
                )
                _, start_off, end_off, wav_path = chunks[chunk_idx]

            if chunk_idx in checkpoints:
                for raw in checkpoints[chunk_idx]:
                    all_segments.append(SubtitleSegment(**raw))
                pct = 10.0 + (85.0 * (chunk_idx + 1) / total_chunks)
                self.store.update_job(
                    job_id,
                    completed_chunks=chunk_idx + 1,
                    progress=round(pct, 1),
                    stage="Resuming...",
                )
                continue

            self.store.update_job(
                job_id,
                stage="Processing...",
            )
            def _on_chunk_prog(frac: float, _cidx: int = chunk_idx) -> None:
                if self._is_cancelled(job_id):
                    return
                pct_live = 10.0 + (85.0 * ((_cidx + frac) / max(1, total_chunks)))
                self.store.update_job(
                    job_id,
                    progress=round(min(95.0, pct_live), 1),
                    stage="Generating subtitles...",
                )

            def _on_status(msg: str) -> None:
                if self._is_cancelled(job_id):
                    return
                self.store.update_job(job_id, stage=msg)

            asr_res = self.asr.transcribe_chunk(
                audio_path=wav_path,
                source_lang=job["source_lang"],
                time_offset=start_off,
                chunk_duration=max(0.0, end_off - start_off),
                progress_callback=_on_chunk_prog,
                status_callback=_on_status,
            )
            chunk_segs: List[SubtitleSegment] = asr_res.get("segments") or []
            detected_lang = asr_res.get("detected_language") or "auto"
            model_used = asr_res.get("model_used") or ""
            device_used = asr_res.get("device_used") or ""
            compute_used = asr_res.get("compute_type_used") or ""
            rtf_val = float(asr_res.get("realtime_factor") or asr_res.get("rtf") or 0.0)
            if rtf_val > 0:
                rtf_samples.append(rtf_val)

            chunk_segs, align_note = self.aligner.align_if_safe(
                segments=chunk_segs,
                audio_path=wav_path,
                language_code=detected_lang,
                time_offset=start_off,
            )

            self.store.save_chunk_checkpoint(
                job_id=job_id,
                chunk_index=chunk_idx,
                start_offset=start_off,
                end_offset=end_off,
                segments=[asdict(s) for s in chunk_segs],
            )
            all_segments.extend(chunk_segs)

            try:
                wav_path.unlink(missing_ok=True)
            except Exception:
                pass

            pct = 10.0 + (85.0 * (chunk_idx + 1) / total_chunks)
            avg_rtf = round(sum(rtf_samples) / len(rtf_samples), 2) if rtf_samples else 0.0
            self.store.update_job(
                job_id,
                completed_chunks=chunk_idx + 1,
                progress=round(pct, 1),
                model_used=model_used,
                device_used=device_used,
                compute_type_used=compute_used,
                realtime_factor=avg_rtf,
                stage="Generating subtitles...",
            )

        total_dur = float(job.get("duration_sec") or 0.0)
        if total_dur <= 0:
            total_dur = self.exporter.probe_duration(input_path) or (float(chunks[-1][2]) if chunks else 0.0)

        if total_dur > 0.2:
            filled: List[SubtitleSegment] = []
            cursor = 0.0
            for seg in all_segments:
                s_t = max(cursor, float(seg.start))
                if s_t >= total_dur:
                    break
                e_t = min(total_dur, max(s_t + 0.10, float(seg.end)))
                if e_t <= s_t:
                    continue
                if s_t - cursor > 0.40:
                    filled.append(
                        SubtitleSegment(
                            index=len(filled) + 1,
                            start=round(cursor, 3),
                            end=round(max(cursor + 0.10, s_t - 0.02), 3),
                            text="\u200b",
                            translated_text="\u200b",
                        )
                    )
                filled.append(
                    SubtitleSegment(
                        index=len(filled) + 1,
                        start=round(s_t, 3),
                        end=round(e_t, 3),
                        text=seg.text,
                        translated_text=seg.translated_text,
                    )
                )
                cursor = e_t
            if total_dur - cursor > 0.20:
                filled.append(
                    SubtitleSegment(
                        index=len(filled) + 1,
                        start=round(cursor + (0.02 if cursor > 0 else 0.0), 3),
                        end=round(total_dur, 3),
                        text="\u200b",
                        translated_text="\u200b",
                    )
                )
            all_segments = filled

        for i, seg in enumerate(all_segments, start=1):
            seg.index = i

        source_srt_path = job_out_dir / f"{stem}.srt"
        write_srt_file(all_segments, source_srt_path, use_translated=False, total_duration=total_dur)
        shutil.rmtree(job_temp_dir, ignore_errors=True)

        self.store.update_job(
            job_id,
            status="captioned",
            progress=100.0,
            duration_sec=round(total_dur, 2),
            stage="Captioned",
            source_srt_path=str(source_srt_path),
            srt_path=str(source_srt_path),
            segments_json=json.dumps([asdict(s) for s in all_segments], ensure_ascii=False),
        )

        # Auto-chain: once ALL caption jobs finish, start Auto Translation automatically!
        if self._auto_chain_translate:
            with self._chain_lock:
                if self._auto_chain_translate:
                    remaining = [
                        j for j in self.store.list_jobs()
                        if j["status"] == "waiting_caption"
                        or (j["status"] == "processing" and self._job_task_type.get(j["id"]) == "caption")
                    ]
                    if not remaining:
                        self._auto_chain_translate = False
                        self.start_auto_translation()

    def _run_translate_job(self, job: dict) -> None:
        job_id = job["id"]
        stem = Path(job["filename"]).stem
        job_out_dir = OUTPUTS_DIR / job_id
        job_out_dir.mkdir(parents=True, exist_ok=True)

        raw_segs = job.get("segments") or []
        if not raw_segs:
            raise ValueError("No captions to translate. Run Auto Caption first.")

        if self._wait_if_paused(job_id, f"Translating to {job['target_lang']}..."):
            self.store.update_job(job_id, status="cancelled", stage="Cancelled")
            return
        segments = [SubtitleSegment(**s) for s in raw_segs]
        self.store.update_job(
            job_id,
            status="processing",
            progress=50.0,
            stage="Translating...",
        )

        translated = self.translator.translate_segments(
            segments=segments,
            source_lang=job["source_lang"],
            target_lang=job["target_lang"],
        )

        final_srt_path = job_out_dir / f"{stem}.srt"
        write_srt_file(translated, final_srt_path, use_translated=True, total_duration=float(job.get("duration_sec") or 0.0))

        self.store.update_job(
            job_id,
            status="completed",
            progress=100.0,
            stage="Completed",
            srt_path=str(final_srt_path),
            segments_json=json.dumps([asdict(s) for s in translated], ensure_ascii=False),
        )
