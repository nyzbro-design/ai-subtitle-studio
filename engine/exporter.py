from __future__ import annotations

import math
import shutil
import subprocess
import sys

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
from pathlib import Path
from typing import List, Tuple

from .config import SubtitleStyle
from .hardware import HardwareMonitor
from .srt_utils import hex_to_ass_color


class VideoExporter:
    """
    FFmpeg audio chunk extractor and subtitle burn-in exporter.
    - Extracts 16kHz mono WAV in chunks so full videos never load into RAM.
    - Detects NVENC (h264_nvenc) and falls back to CPU (libx264).
    - Never overwrites original videos.
    """

    def __init__(self, hardware: HardwareMonitor) -> None:
        self.hardware = hardware
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            try:
                import imageio_ffmpeg  # type: ignore
                ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
            except Exception:
                ffmpeg_bin = None
        self.ffmpeg = ffmpeg_bin or "ffmpeg"
        self.ffprobe = shutil.which("ffprobe") or "ffprobe"

    def probe_duration(self, media_path: Path) -> float:
        # 1. Fast in-process probe via PyAV (zero subprocesses, works without ffprobe.exe)
        try:
            import av  # type: ignore
            with av.open(str(media_path)) as container:
                if container.duration:
                    return max(0.0, float(container.duration) / 1_000_000.0)
                for s in container.streams:
                    if s.duration and s.time_base:
                        return max(0.0, float(s.duration * s.time_base))
        except Exception:
            pass
        # 2. ffprobe fallback
        try:
            res = subprocess.run(
                [
                    self.ffprobe,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(media_path),
                ],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=_NO_WINDOW,
            )
            if res.returncode == 0 and res.stdout.strip():
                return max(0.0, float(res.stdout.strip()))
        except Exception:
            pass
        # 3. ffmpeg -i Duration: HH:MM:SS.xx fallback
        try:
            import re
            res = subprocess.run(
                [self.ffmpeg, "-i", str(media_path)],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=_NO_WINDOW,
            )
            m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", res.stderr or "")
            if m:
                h, mn, sc = int(m.group(1)), int(m.group(2)), float(m.group(3))
                return max(0.0, h * 3600 + mn * 60 + sc)
        except Exception:
            pass
        return 0.0

    def extract_audio_chunks(
        self,
        video_path: Path,
        chunks_dir: Path,
        chunk_duration_sec: int = 300,
        known_duration: float = 0.0,
    ) -> List[Tuple[int, float, float, Path]]:
        """
        Stream-extract audio from video directly into 16kHz mono WAV chunks.
        Returns list of (chunk_index, start_offset, end_offset, wav_path).
        """
        chunks_dir.mkdir(parents=True, exist_ok=True)
        total_dur = known_duration if known_duration > 0 else self.probe_duration(video_path)
        if total_dur <= 0:
            # Fallback: extract single WAV then probe its duration
            single = chunks_dir / "chunk_0000.wav"
            self._extract_single_wav(video_path, single)
            dur = self.probe_duration(single)
            return [(0, 0.0, dur, single)]

        num_chunks = max(1, math.ceil(total_dur / max(30, chunk_duration_sec)))
        chunks: List[Tuple[int, float, float, Path]] = []
        for idx in range(num_chunks):
            start = idx * chunk_duration_sec
            end = min(total_dur, (idx + 1) * chunk_duration_sec)
            out_wav = chunks_dir / f"chunk_{idx:04d}.wav"
            if not out_wav.exists() or out_wav.stat().st_size == 0:
                cmd = [
                    self.ffmpeg,
                    "-y",
                    "-ss",
                    str(start),
                    "-t",
                    str(max(0.1, end - start)),
                    "-i",
                    str(video_path),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                    str(out_wav),
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600, creationflags=_NO_WINDOW)
                if proc.returncode != 0:
                    raise RuntimeError(f"FFmpeg audio extraction failed: {proc.stderr[-400:]}")
            chunks.append((idx, float(start), float(end), out_wav))
        return chunks

    def _extract_single_wav(self, video_path: Path, out_wav: Path) -> None:
        cmd = [
            self.ffmpeg,
            "-y",
            "-i",
            str(video_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(out_wav),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600, creationflags=_NO_WINDOW)
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg audio extraction failed: {proc.stderr[-400:]}")

    def burn_subtitles(
        self,
        input_video: Path,
        srt_path: Path,
        output_video: Path,
        style: SubtitleStyle,
        prefer_nvenc: bool = True,
    ) -> str:
        """
        Burn SRT subtitles into a new video file (never overwrites input_video).
        Returns the encoder used ('h264_nvenc' or 'libx264').
        """
        if output_video.resolve() == input_video.resolve():
            raise ValueError("Refusing to overwrite original video file.")

        output_video.parent.mkdir(parents=True, exist_ok=True)

        # Build ASS force_style string
        align_map = {"Bottom": 2, "Center": 5, "Top": 8}
        alignment = align_map.get(style.position, 2)
        primary_col = hex_to_ass_color(style.text_color, "00")
        back_col = "&H80000000" if style.background else "&H00000000"
        border_style = 4 if style.background else 1
        outline_px = 2 if style.outline else 0

        force_style = (
            f"FontName={style.font_name},"
            f"FontSize={int(style.font_size)},"
            f"PrimaryColour={primary_col},"
            f"BackColour={back_col},"
            f"BorderStyle={border_style},"
            f"Outline={outline_px},"
            f"Alignment={alignment},"
            f"MarginV=24"
        )

        # Escape path for FFmpeg subtitles filter (handle Windows colons & backslashes)
        escaped_srt = str(srt_path.resolve()).replace("\\", "/").replace(":", "\\:")
        vf_filter = f"subtitles='{escaped_srt}':force_style='{force_style}'"

        use_nvenc = prefer_nvenc and self.hardware.detect_nvenc_available()
        encoders_to_try = (
            [("h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23"]),
             ("libx264", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"])]
            if use_nvenc
            else [("libx264", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"])]
        )

        last_err = ""
        for enc_name, enc_flags in encoders_to_try:
            cmd = [
                self.ffmpeg,
                "-y",
                "-i",
                str(input_video),
                "-vf",
                vf_filter,
                *enc_flags,
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                str(output_video),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3600, creationflags=_NO_WINDOW)
            if proc.returncode == 0 and output_video.exists() and output_video.stat().st_size > 0:
                return enc_name
            last_err = proc.stderr[-500:]

        raise RuntimeError(f"FFmpeg video export failed: {last_err}")
