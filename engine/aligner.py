from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Tuple

from .config import EngineSettings
from .hardware import HardwareMonitor
from .srt_utils import SubtitleSegment

logger = logging.getLogger("ai_subtitle_studio.aligner")


class WhisperXAligner:
    """
    Optional WhisperX forced-alignment wrapper.
    - Runs ONLY when enabled, whisperx is installed, and sufficient RAM/VRAM is free.
    - Never forces WhisperX if memory is tight or alignment fails.
    - Immediately frees alignment model after use to keep 8GB RAM safe.
    """

    def __init__(self, hardware: HardwareMonitor, settings: EngineSettings) -> None:
        self.hardware = hardware
        self.settings = settings

    def align_if_safe(
        self,
        segments: List[SubtitleSegment],
        audio_path: Path,
        language_code: str,
        time_offset: float = 0.0,
    ) -> Tuple[List[SubtitleSegment], str]:
        if not segments:
            return segments, "skipped (no segments)"
        if not self.settings.enable_whisperx:
            return segments, "disabled in settings"

        ok, reason = self.hardware.can_run_whisperx()
        if not ok:
            return segments, f"skipped ({reason})"

        try:
            import whisperx  # type: ignore
        except ImportError:
            return segments, "skipped (whisperx not installed)"

        snap = self.hardware.get_snapshot()
        device = "cuda" if snap.cuda_compatible and snap.vram_free_mb >= 1800 else "cpu"
        align_model = None
        metadata = None

        try:
            lang = (language_code or "en").split("-")[0]
            align_model, metadata = whisperx.load_align_model(language_code=lang, device=device)
            audio = whisperx.load_audio(str(audio_path))
            local_segs = [
                {
                    "start": max(0.0, s.start - time_offset),
                    "end": max(0.0, s.end - time_offset),
                    "text": s.text,
                }
                for s in segments
            ]
            result = whisperx.align(
                local_segs,
                align_model,
                metadata,
                audio,
                device,
                return_char_alignments=False,
            )
            aligned_raw = result.get("segments", [])
            if aligned_raw and len(aligned_raw) == len(segments):
                for orig, al in zip(segments, aligned_raw):
                    if "start" in al and "end" in al:
                        orig.start = round(float(al["start"]) + time_offset, 3)
                        orig.end = round(float(al["end"]) + time_offset, 3)
                return segments, f"aligned ({device})"
            return segments, "fallback (segment count mismatch)"
        except Exception as exc:
            logger.warning("WhisperX alignment skipped due to error: %s", exc)
            return segments, f"skipped ({exc})"
        finally:
            del align_model, metadata
            self.hardware.release_memory()
