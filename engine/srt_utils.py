from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List


@dataclass
class SubtitleSegment:
    index: int
    start: float
    end: float
    text: str
    translated_text: str = ""


def format_srt_timestamp(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    total_ms = int(round(seconds * 1000.0))
    ms = total_ms % 1000
    total_sec = total_ms // 1000
    sec = total_sec % 60
    total_min = total_sec // 60
    minute = total_min % 60
    hour = total_min // 60
    return f"{hour:02d}:{minute:02d}:{sec:02d},{ms:03d}"


def segments_to_srt(
    segments: Iterable[SubtitleSegment],
    use_translated: bool = True,
    total_duration: float = 0.0,
) -> str:
    valid_items = []
    for seg in segments:
        body = (seg.translated_text if (use_translated and seg.translated_text) else seg.text).strip()
        if not body:
            continue
        s_t = max(0.0, float(seg.start))
        e_t = max(float(seg.end), s_t + 0.1)
        if total_duration > 0.2:
            if s_t >= total_duration:
                continue
            if e_t > total_duration:
                e_t = total_duration
            if e_t <= s_t:
                continue
        valid_items.append((s_t, e_t, body))

    if total_duration > 0.2:
        if valid_items:
            if valid_items[0][0] > 0.25:
                valid_items.insert(0, (0.0, 0.100, "\u200b"))
            if valid_items[-1][1] < total_duration - 0.15:
                end_t = round(total_duration, 3)
                start_t = round(max(valid_items[-1][1] + 0.01, end_t - 0.100), 3)
                if start_t < end_t:
                    valid_items.append((start_t, end_t, "\u200b"))
        else:
            valid_items.append((0.0, 0.100, "\u200b"))
            valid_items.append((round(max(0.11, total_duration - 0.100), 3), round(total_duration, 3), "\u200b"))

    lines: List[str] = []
    for idx, (s_t, e_t, body) in enumerate(valid_items, start=1):
        start_str = format_srt_timestamp(s_t)
        end_str = format_srt_timestamp(e_t)
        lines.append(f"{idx}\n{start_str} --> {end_str}\n{body}\n")
    return "\n".join(lines)


def write_srt_file(
    segments: Iterable[SubtitleSegment],
    output_path: Path,
    use_translated: bool = True,
    total_duration: float = 0.0,
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    content = segments_to_srt(segments, use_translated=use_translated, total_duration=total_duration)
    output_path.write_text(content, encoding="utf-8")
    return output_path


def hex_to_ass_color(hex_color: str, alpha_hex: str = "00") -> str:
    """Convert #RRGGBB to ASS &HAABBGGRR format."""
    c = hex_color.strip().lstrip("#")
    if len(c) != 6:
        c = "FFFFFF"
    rr, gg, bb = c[0:2], c[2:4], c[4:6]
    return f"&H{alpha_hex}{bb}{gg}{rr}".upper()
