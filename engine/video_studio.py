from __future__ import annotations
import sys

import logging
import os
import re
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("ai_subtitle_studio.video_studio")
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

RESOLUTION_MAP: Dict[str, Dict[str, tuple[int, int]]] = {
    "16:9": {"480p": (854, 480), "720p": (1280, 720), "1080p": (1920, 1080), "2k": (2560, 1440), "4k": (3840, 2160)},
    "9:16": {"480p": (480, 854), "720p": (720, 1280), "1080p": (1080, 1920), "2k": (1440, 2560), "4k": (2160, 3840)},
    "1:1": {"480p": (480, 480), "720p": (720, 720), "1080p": (1080, 1080), "2k": (1440, 1440), "4k": (2160, 2160)},
    "4:5": {"480p": (480, 600), "720p": (720, 900), "1080p": (1080, 1350), "2k": (1440, 1800), "4k": (2160, 2700)},
    "4:3": {"480p": (640, 480), "720p": (960, 720), "1080p": (1440, 1080), "2k": (1920, 1440), "4k": (2880, 2160)},
    "21:9": {"480p": (1120, 480), "720p": (1680, 720), "1080p": (2520, 1080), "2k": (3360, 1440), "4k": (5040, 2160)},
}


def _find_ffmpeg() -> str:
    b = shutil.which("ffmpeg")
    if b:
        return b
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def _find_ffprobe() -> str:
    b = shutil.which("ffprobe")
    if b:
        return b
    return "ffprobe"


def _has_audio_stream(video_path: str) -> bool:
    try:
        proc = subprocess.run(
            [
                _find_ffprobe(),
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=index",
                "-of",
                "csv=p=0",
                video_path,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=6,
            creationflags=NO_WINDOW,
        )
        return bool((proc.stdout or "").strip())
    except Exception:
        return True


def list_system_fonts() -> List[dict]:
    """Scan installed system fonts (Windows/Linux/macOS) for FFmpeg drawtext/subtitles."""
    dirs: List[Path] = []
    if os.name == "nt":
        win_dir = os.environ.get("WINDIR", r"C:\Windows")
        dirs.append(Path(win_dir) / "Fonts")
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            dirs.append(Path(local_app) / "Microsoft" / "Windows" / "Fonts")
    else:
        dirs.extend([
            Path("/usr/share/fonts"),
            Path("/usr/local/share/fonts"),
            Path("/System/Library/Fonts"),
            Path("/Library/Fonts"),
        ])

    seen = set()
    fonts: List[dict] = []
    for d in dirs:
        if not d.exists():
            continue
        try:
            iterator = d.rglob("*") if d.name != "Fonts" else d.iterdir()
            for p in iterator:
                if not p.is_file():
                    continue
                if p.suffix.lower() not in (".ttf", ".otf", ".ttc"):
                    continue
                stem = p.stem.replace("_", " ").strip()
                key = stem.lower()
                if key in seen:
                    continue
                seen.add(key)
                fonts.append({"name": stem, "path": str(p)})
        except Exception:
            continue

    fonts.sort(key=lambda x: x["name"].lower())
    return fonts


def _escape_ffmpeg_path(path_str: str) -> str:
    p = path_str.replace("\\", "/")
    p = p.replace(":", "\\:")
    p = p.replace("'", "\\'")
    return p


def _escape_drawtext_text(txt: str) -> str:
    return (
        (txt or "")
        .replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
        .replace("\r", "")
        .replace("\n", "\\n")
    )


def _hex_to_ffmpeg_color(hex_color: str, opacity: float) -> str:
    c = (hex_color or "#ffffff").strip().lstrip("#")
    if len(c) != 6:
        c = "ffffff"
    alpha = max(0.05, min(1.0, float(opacity)))
    return f"0x{c}@{alpha:.2f}"


def _hex_to_ass_color(hex_color: str) -> str:
    c = (hex_color or "#ffffff").strip().lstrip("#")
    if len(c) != 6:
        c = "ffffff"
    r, g, b = c[0:2], c[2:4], c[4:6]
    return f"&H00{b}{g}{r}"


def _fmt_srt_ts(sec: float) -> str:
    sec = max(0.0, float(sec))
    total_ms = int(round(sec * 1000.0))
    ms = total_ms % 1000
    s = (total_ms // 1000) % 60
    m = (total_ms // 60000) % 60
    h = total_ms // 3600000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _hex_to_ass_bgr(hex_col: str) -> str:
    h = (hex_col or "#ffffff").strip().lstrip("#")
    if len(h) != 6:
        h = "ffffff"
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{b}{g}{r}&".upper()


def _hex_to_ass_alpha(opacity: float) -> str:
    op = max(0.0, min(1.0, float(opacity)))
    a = int(round((1.0 - op) * 255))
    return f"&H{a:02X}&"


def _escape_ass_text(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace("{", "(").replace("}", ")")


def _fmt_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    hh = int(sec // 3600)
    mm = int((sec % 3600) // 60)
    ss = sec % 60
    return f"{hh}:{mm:02d}:{ss:05.2f}"


def _write_dual_wm_ass(
    out_path: Path,
    w: int,
    h: int,
    text1: str,
    col1: str,
    stroke_col1: str,
    text2: str,
    col2: str,
    stroke_col2: str,
    font_name: str,
    font_px: int,
    stroke_w: int,
    opacity: float,
    wm_x: float,
    wm_y: float,
    anim: str = "none",
    anim_speed: float = 1.0,
    runs: list = None,
    bg_enabled: bool = False,
    bg_color: str = "#000000",
    bg_opacity: float = 0.65,
    glow_enabled: bool = False,
    glow_color: str = "#38bdf8",
    glow_blur: int = 12,
    shadow_enabled: bool = False,
    shadow_color: str = "#000000",
    shadow_blur: int = 6,
) -> bool:
    has_runs = bool(runs and any(str(r.get("text") or "").strip() for r in runs if isinstance(r, dict)))
    if not has_runs and not text1 and not text2:
        return False
    px_x = max(10, min(w - 10, int(round(w * wm_x))))
    px_y = max(10, min(h - 10, int(round(h * wm_y))))
    fn = font_name or "Arial"
    alpha = _hex_to_ass_alpha(opacity)
    bw = max(0, int(stroke_w))
    parts = []
    if has_runs:
        for r in runs:
            if not isinstance(r, dict):
                continue
            rt = str(r.get("text") or "")
            if not rt:
                continue
            if rt == "\n":
                parts.append("\\N")
                continue
            rc = _hex_to_ass_bgr(str(r.get("color") or col1 or "#ffffff"))
            rsc = _hex_to_ass_bgr(str(r.get("strokeColor") or stroke_col1 or "#ffffff"))
            rf = str(r.get("font") or "").strip()
            rb = 1 if r.get("bold", True) else 0
            ri = 1 if r.get("italic", False) else 0
            ftag = f"\\fn{rf}" if rf else ""
            parts.append(
                f"{{{ftag}\\b{rb}\\i{ri}\\1c{rc}\\3c{rsc}\\bord{bw}\\1a{alpha}\\3a{alpha}}}{_escape_ass_text(rt)}"
            )
    else:
        if text1:
            parts.append(
                f"{{\\1c{_hex_to_ass_bgr(col1)}\\3c{_hex_to_ass_bgr(stroke_col1)}\\bord{bw}\\1a{alpha}\\3a{alpha}}}{_escape_ass_text(text1)}"
            )
        if text2:
            sep = " " if text1 else ""
            parts.append(
                f"{sep}{{\\1c{_hex_to_ass_bgr(col2)}\\3c{_hex_to_ass_bgr(stroke_col2)}\\bord{bw}\\1a{alpha}\\3a{alpha}}}{_escape_ass_text(text2)}"
            )
    styled_txt = "".join(parts)
    spd = max(0.2, min(3.0, float(anim_speed or 1.0)))
    anim = (anim or "none").lower()

    events = []
    if anim == "none":
        events.append(f"Dialogue: 0,0:00:00.00,9:59:59.00,Wm,,0,0,0,,{{\\an5\\pos({px_x},{px_y})}}{styled_txt}")
    else:
        base_dur = {
            "float": 3.0, "drift": 4.0, "fly_lr": 5.0, "bounce": 1.6,
            "orbit": 3.5, "spin": 3.0, "sway": 2.4, "pulse": 1.8,
        }.get(anim, 3.0)
        dur = max(0.35, base_dur / spd)
        total_sec = 3600.0
        max_cycles = min(600, int(total_sec // dur) + 1)
        amp_x = max(24, int(w * 0.08))
        amp_y = max(18, int(h * 0.035))
        t = 0.0
        for _ in range(max_cycles):
            if t >= total_sec:
                break
            half = dur / 2.0
            half_ms = int(round(half * 1000))
            dur_ms = int(round(dur * 1000))
            if anim == "float":
                events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t + half)},Wm,,0,0,0,,{{\\an5\\move({px_x},{px_y},{px_x},{max(10, px_y - amp_y)})}}{styled_txt}")
                events.append(f"Dialogue: 0,{_fmt_ass_time(t + half)},{_fmt_ass_time(t + dur)},Wm,,0,0,0,,{{\\an5\\move({px_x},{max(10, px_y - amp_y)},{px_x},{px_y})}}{styled_txt}")
            elif anim == "drift":
                lx, rx = max(10, px_x - amp_x), min(w - 10, px_x + amp_x)
                events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t + half)},Wm,,0,0,0,,{{\\an5\\move({lx},{px_y},{rx},{px_y})}}{styled_txt}")
                events.append(f"Dialogue: 0,{_fmt_ass_time(t + half)},{_fmt_ass_time(t + dur)},Wm,,0,0,0,,{{\\an5\\move({rx},{px_y},{lx},{px_y})}}{styled_txt}")
            elif anim == "fly_lr":
                events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t + dur)},Wm,,0,0,0,,{{\\an5\\move({-int(w*0.25)},{px_y},{int(w*1.25)},{px_y})}}{styled_txt}")
            elif anim == "bounce":
                by = max(10, px_y - int(amp_y * 1.4))
                events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t + half)},Wm,,0,0,0,,{{\\an5\\move({px_x},{px_y},{px_x},{by})}}{styled_txt}")
                events.append(f"Dialogue: 0,{_fmt_ass_time(t + half)},{_fmt_ass_time(t + dur)},Wm,,0,0,0,,{{\\an5\\move({px_x},{by},{px_x},{px_y})}}{styled_txt}")
            elif anim == "orbit":
                q = dur / 4.0
                pts = [(px_x + amp_x, px_y), (px_x, px_y - amp_y), (px_x - amp_x, px_y), (px_x, px_y + amp_y)]
                for i in range(4):
                    p1, p2 = pts[i], pts[(i + 1) % 4]
                    events.append(f"Dialogue: 0,{_fmt_ass_time(t + i*q)},{_fmt_ass_time(t + (i+1)*q)},Wm,,0,0,0,,{{\\an5\\move({p1[0]},{p1[1]},{p2[0]},{p2[1]})}}{styled_txt}")
            elif anim == "spin":
                events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t + dur)},Wm,,0,0,0,,{{\\an5\\pos({px_x},{px_y})\\frz0\\t(0,{dur_ms},\\frz-360)}}{styled_txt}")
            elif anim == "sway":
                events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t + half)},Wm,,0,0,0,,{{\\an5\\pos({px_x},{px_y})\\frz-12\\t(0,{half_ms},\\frz12)}}{styled_txt}")
                events.append(f"Dialogue: 0,{_fmt_ass_time(t + half)},{_fmt_ass_time(t + dur)},Wm,,0,0,0,,{{\\an5\\pos({px_x},{px_y})\\frz12\\t(0,{half_ms},\\frz-12)}}{styled_txt}")
            elif anim == "pulse":
                events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t + half)},Wm,,0,0,0,,{{\\an5\\pos({px_x},{px_y})\\fscx100\\fscy100\\t(0,{half_ms},\\fscx118\\fscy118)}}{styled_txt}")
                events.append(f"Dialogue: 0,{_fmt_ass_time(t + half)},{_fmt_ass_time(t + dur)},Wm,,0,0,0,,{{\\an5\\pos({px_x},{px_y})\\fscx118\\fscy118\\t(0,{half_ms},\\fscx100\\fscy100)}}{styled_txt}")
            else:
                events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t + dur)},Wm,,0,0,0,,{{\\an5\\pos({px_x},{px_y})}}{styled_txt}")
            t += dur

    ass = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {w}\n"
        f"PlayResY: {h}\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Wm,{fn},{font_px},&H00FFFFFF,&H000000FF,{_hex_to_ass_color(bg_color) if bg_enabled else '&H00FFFFFF'},{_hex_to_ass_color(shadow_color) if shadow_enabled else '&H00000000'},-1,0,0,0,100,100,0,0,{3 if bg_enabled else 1},{max(6, bw) if bg_enabled else bw},{max(2, shadow_blur // 2) if shadow_enabled else 0},5,0,0,0,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        + "\n".join(events + ([ev.replace(",Wm,,0,0,0,,{", f",Wm,,0,0,0,,{{\\blur{max(2, glow_blur)}\\3c{_hex_to_ass_bgr(glow_color)}\\3a&H30&").replace("Dialogue: 0,", "Dialogue: 0,") for ev in events] if glow_enabled else [])) + "\n"
    )
    out_path.write_text(ass, encoding="utf-8")
    return True



def _write_multi_wm_ass(out_path: Path, w: int, h: int, watermarks: list, scale_ref: float) -> bool:
    """Write unlimited dual-color animated watermarks into a single valid ASS subtitle file."""
    if not watermarks or not isinstance(watermarks, list):
        return False
    styles = []
    events = []
    for idx, wm in enumerate(watermarks):
        if not isinstance(wm, dict):
            continue
        t1 = str(wm.get("text1") or "").strip()
        t2 = str(wm.get("text2") or "").strip()
        if not t1 and not t2:
            continue
        c1 = str(wm.get("col1") or "#000000")
        s1 = str(wm.get("stroke1") or "#ffffff")
        c2 = str(wm.get("col2") or "#dc2626")
        s2 = str(wm.get("stroke2") or "#ffffff")
        fn = str(wm.get("font") or "").strip() or "Arial"
        fpx = max(12, int(round(int(wm.get("size", 30)) * scale_ref)))
        sw = max(0, int(round(int(wm.get("strokeW", 2)) * scale_ref * 0.75)))
        op = max(0.08, min(1.0, float(wm.get("opacity", 1.0))))
        wx = max(0.02, min(0.98, float(wm.get("x", 0.5))))
        wy = max(0.02, min(0.98, float(wm.get("y", 0.14))))
        anim = str(wm.get("anim") or "none").lower()
        spd = max(0.2, min(3.0, float(wm.get("animSpeed", 1.0) or 1.0)))

        st_name = f"Wm{idx}"
        styles.append(f"Style: {st_name},{fn},{fpx},&H00FFFFFF,&H000000FF,&H00FFFFFF,&H00000000,-1,0,0,0,100,100,0,0,1,{sw},0,5,0,0,0,1")
        alpha = _hex_to_ass_alpha(op)
        parts = []
        if t1:
            parts.append(f"{{\\1c{_hex_to_ass_bgr(c1)}\\3c{_hex_to_ass_bgr(s1)}\\bord{sw}\\1a{alpha}\\3a{alpha}}}{_escape_ass_text(t1)}")
        if t2:
            sep = " " if t1 else ""
            parts.append(f"{sep}{{\\1c{_hex_to_ass_bgr(c2)}\\3c{_hex_to_ass_bgr(s2)}\\bord{sw}\\1a{alpha}\\3a{alpha}}}{_escape_ass_text(t2)}")
        styled_txt = "".join(parts)
        px_x = max(10, min(w - 10, int(round(w * wx))))
        px_y = max(10, min(h - 10, int(round(h * wy))))

        if anim == "none":
            events.append(f"Dialogue: 0,0:00:00.00,9:59:59.00,{st_name},,0,0,0,,{{\\an5\\pos({px_x},{px_y})}}{styled_txt}")
        else:
            base_dur = {"float": 3.0, "drift": 4.0, "fly_lr": 5.0, "bounce": 1.6, "orbit": 3.5, "spin": 3.0, "sway": 2.4, "pulse": 1.8}.get(anim, 3.0)
            dur = max(0.35, base_dur / spd)
            total_sec = 3600.0
            max_cycles = min(400, int(total_sec // dur) + 1)
            amp_x = max(24, int(w * 0.08))
            amp_y = max(18, int(h * 0.035))
            t = 0.0
            for _ in range(max_cycles):
                if t >= total_sec:
                    break
                half = dur / 2.0
                half_ms = int(round(half * 1000))
                dur_ms = int(round(dur * 1000))
                if anim == "float":
                    events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t+half)},{st_name},,0,0,0,,{{\\an5\\move({px_x},{px_y},{px_x},{max(10,px_y-amp_y)})}}{styled_txt}")
                    events.append(f"Dialogue: 0,{_fmt_ass_time(t+half)},{_fmt_ass_time(t+dur)},{st_name},,0,0,0,,{{\\an5\\move({px_x},{max(10,px_y-amp_y)},{px_x},{px_y})}}{styled_txt}")
                elif anim == "drift":
                    lx, rx = max(10, px_x - amp_x), min(w - 10, px_x + amp_x)
                    events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t+half)},{st_name},,0,0,0,,{{\\an5\\move({lx},{px_y},{rx},{px_y})}}{styled_txt}")
                    events.append(f"Dialogue: 0,{_fmt_ass_time(t+half)},{_fmt_ass_time(t+dur)},{st_name},,0,0,0,,{{\\an5\\move({rx},{px_y},{lx},{px_y})}}{styled_txt}")
                elif anim == "fly_lr":
                    events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t+dur)},{st_name},,0,0,0,,{{\\an5\\move({-int(w*0.25)},{px_y},{int(w*1.25)},{px_y})}}{styled_txt}")
                elif anim == "bounce":
                    by = max(10, px_y - int(amp_y * 1.4))
                    events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t+half)},{st_name},,0,0,0,,{{\\an5\\move({px_x},{px_y},{px_x},{by})}}{styled_txt}")
                    events.append(f"Dialogue: 0,{_fmt_ass_time(t+half)},{_fmt_ass_time(t+dur)},{st_name},,0,0,0,,{{\\an5\\move({px_x},{by},{px_x},{px_y})}}{styled_txt}")
                elif anim == "orbit":
                    q = dur / 4.0
                    pts = [(px_x + amp_x, px_y), (px_x, px_y - amp_y), (px_x - amp_x, px_y), (px_x, px_y + amp_y)]
                    for i in range(4):
                        p1, p2 = pts[i], pts[(i + 1) % 4]
                        events.append(f"Dialogue: 0,{_fmt_ass_time(t+i*q)},{_fmt_ass_time(t+(i+1)*q)},{st_name},,0,0,0,,{{\\an5\\move({p1[0]},{p1[1]},{p2[0]},{p2[1]})}}{styled_txt}")
                elif anim == "spin":
                    events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t+dur)},{st_name},,0,0,0,,{{\\an5\\pos({px_x},{px_y})\\frz0\\t(0,{dur_ms},\\frz-360)}}{styled_txt}")
                elif anim == "sway":
                    events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t+half)},{st_name},,0,0,0,,{{\\an5\\pos({px_x},{px_y})\\frz-12\\t(0,{half_ms},\\frz12)}}{styled_txt}")
                    events.append(f"Dialogue: 0,{_fmt_ass_time(t+half)},{_fmt_ass_time(t+dur)},{st_name},,0,0,0,,{{\\an5\\pos({px_x},{px_y})\\frz12\\t(0,{half_ms},\\frz-12)}}{styled_txt}")
                elif anim == "pulse":
                    events.append(f"Dialogue: 0,{_fmt_ass_time(t)},{_fmt_ass_time(t+half)},{st_name},,0,0,0,,{{\\an5\\pos({px_x},{px_y})\\fscx100\\fscy100\\t(0,{half_ms},\\fscx118\\fscy118)}}{styled_txt}")
                    events.append(f"Dialogue: 0,{_fmt_ass_time(t+half)},{_fmt_ass_time(t+dur)},{st_name},,0,0,0,,{{\\an5\\pos({px_x},{px_y})\\fscx118\\fscy118\\t(0,{half_ms},\\fscx100\\fscy100)}}{styled_txt}")
                t += dur

    if not events:
        return False
    ass = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {w}\n"
        f"PlayResY: {h}\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        + "\n".join(styles) + "\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        + "\n".join(events) + "\n"
    )
    out_path.write_text(ass, encoding="utf-8")
    return True


def _write_temp_srt(segments: List[dict], out_path: Path, source: str = "translated") -> bool:
    blocks: List[str] = []
    idx = 1
    for seg in segments or []:
        if not isinstance(seg, dict):
            continue
        start = float(seg.get("start", 0.0) or 0.0)
        end = float(seg.get("end", start + 0.5) or (start + 0.5))
        if end <= start:
            end = start + 0.4
        trans = str(seg.get("translated_text") or "").strip()
        orig = str(seg.get("text") or "").strip()
        txt = orig if source == "original" else (trans or orig)
        if not txt:
            continue
        blocks.append(f"{idx}\n{_fmt_srt_ts(start)} --> {_fmt_srt_ts(end)}\n{txt}")
        idx += 1
    if not blocks:
        return False
    out_path.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")
    return True



def _ffmpeg_safe_vocal_suppress(ffmpeg: str, video_path: str, out_bg_wav: str, tmpdir: str) -> bool:
    """Safe speech-band suppression that ALWAYS keeps music & SFX clearly audible (never silent on dual-mono)."""
    try:
        cf = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        cmd_eq = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", video_path, "-vn",
            "-af", (
                "equalizer=f=320:t=q:w=1.2:g=-12,"
                "equalizer=f=950:t=q:w=1.0:g=-15,"
                "equalizer=f=2400:t=q:w=1.1:g=-14,"
                "equalizer=f=4000:t=q:w=1.4:g=-9,"
                "bass=g=5:f=110,treble=g=3:f=8000,volume=1.35,alimiter=limit=0.95"
            ),
            "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", out_bg_wav,
        ]
        res = subprocess.run(cmd_eq, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=cf, check=False)
        return res.returncode == 0 and os.path.exists(out_bg_wav) and os.path.getsize(out_bg_wav) > 0
    except Exception as ff_exc:
        logger.warning("FFmpeg safe vocal suppress failed: %s", ff_exc)
        return False


def _find_venv_python_with_uvr() -> Optional[str]:
    """Locate .venv/Scripts/python.exe when running from a frozen PyInstaller EXE."""
    candidates: List[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        # dist/AI Subtitle Studio/AI Subtitle Studio.exe -> ../../.venv/Scripts/python.exe
        for up in [exe_dir, exe_dir.parent, exe_dir.parent.parent]:
            candidates.append(up / ".venv" / "Scripts" / "python.exe")
    else:
        base = Path(__file__).resolve().parent.parent
        candidates.append(base / ".venv" / "Scripts" / "python.exe")
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def _run_uvr_via_venv_subprocess(venv_py: str, orig_wav: str, sep_dir: str, out_bg_wav: str) -> bool:
    """Invoke audio-separator (UVR-MDX-NET Voc_FT) inside .venv Python from a frozen EXE."""
    helper = (
        "import os, sys, shutil; "
        "from audio_separator.separator import Separator; "
        "orig, sdir, dest = sys.argv[1], sys.argv[2], sys.argv[3]; "
        "os.makedirs(sdir, exist_ok=True); "
        "sep = Separator(output_dir=sdir, output_format='WAV'); "
        "sep.load_model(model_filename='UVR-MDX-NET-Voc_FT.onnx'); "
        "produced = sep.separate(orig); "
        "inst = next((f if os.path.isabs(f) else os.path.join(sdir, f) for f in produced "
        "if any(k in os.path.basename(f).lower() for k in ('instrumental','no_vocal','other'))), "
        "(produced[0] if os.path.isabs(produced[0]) else os.path.join(sdir, produced[0])) if produced else None); "
        "assert inst and os.path.exists(inst), 'No instrumental stem produced'; "
        "shutil.copyfile(inst, dest)"
    )
    cf = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    res = subprocess.run(
        [venv_py, "-c", helper, orig_wav, sep_dir, out_bg_wav],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=cf,
        check=False,
    )
    if res.returncode != 0:
        logger.warning("Venv UVR subprocess failed (rc=%s): %s", res.returncode, (res.stderr or "")[-400:])
        return False
    return os.path.exists(out_bg_wav) and os.path.getsize(out_bg_wav) > 1000


def _inline_remove_voice_temp(ffmpeg: str, video_path: str, out_bg_wav: str, tmpdir: str) -> Tuple[bool, str]:
    """Remove human speech cleanly using UVR-MDX-NET Voc_FT (in-process OR .venv subprocess when frozen)."""
    orig_wav = os.path.join(tmpdir, "vs_orig.wav")
    sep_dir = os.path.join(tmpdir, "vs_sep")
    os.makedirs(sep_dir, exist_ok=True)
    try:
        from engine.vocal_remover import _extract_wav_16k_or_44k
        _extract_wav_16k_or_44k(ffmpeg, video_path, orig_wav, sr=44100, channels=2)
    except Exception as exc:
        logger.warning("Failed to extract WAV for UVR (%s)", exc)
        return _ffmpeg_safe_vocal_suppress(ffmpeg, video_path, out_bg_wav, tmpdir), "FFmpeg EQ"

    # 1. Try in-process audio-separator first
    try:
        from engine.vocal_remover import _apply_silero_vad_mask
        from audio_separator.separator import Separator  # type: ignore
        sep = Separator(output_dir=sep_dir, output_format="WAV")
        sep.load_model(model_filename="UVR-MDX-NET-Voc_FT.onnx")
        produced = sep.separate(orig_wav)
        inst_wav = None
        for f in produced:
            fp = f if os.path.isabs(f) else os.path.join(sep_dir, f)
            low = os.path.basename(fp).lower()
            if "instrumental" in low or "no_vocal" in low or "other" in low:
                inst_wav = fp
                break
        if not inst_wav and produced:
            inst_wav = produced[0] if os.path.isabs(produced[0]) else os.path.join(sep_dir, produced[0])
        if inst_wav and os.path.exists(inst_wav):
            if not _apply_silero_vad_mask(orig_wav, inst_wav, out_bg_wav):
                shutil.copyfile(inst_wav, out_bg_wav)
            if os.path.exists(out_bg_wav) and os.path.getsize(out_bg_wav) > 1000:
                return True, "UVR-MDX-NET Voc_FT"
    except Exception as exc:
        logger.info("In-process UVR unavailable (%s); trying .venv subprocess...", exc)

    # 2. If running from PyInstaller EXE, invoke .venv\Scripts\python.exe directly!
    venv_py = _find_venv_python_with_uvr()
    if venv_py:
        if _run_uvr_via_venv_subprocess(venv_py, orig_wav, sep_dir, out_bg_wav):
            return True, "UVR-MDX-NET Voc_FT"

    # 3. Last-resort safe EQ fallback
    return _ffmpeg_safe_vocal_suppress(ffmpeg, video_path, out_bg_wav, tmpdir), "FFmpeg EQ (fallback)"


def _unique_dest_path(target_dir: Path, filename: str) -> Path:
    dest = target_dir / filename
    if not dest.exists():
        return dest
    stem = dest.stem
    suf = dest.suffix
    i = 1
    while True:
        cand = target_dir / f"{stem}_{i}{suf}"
        if not cand.exists():
            return cand
        i += 1


class VideoStudioManager:
    """Thread-safe batch video editor connected with Subtitles (SRT) & AI Khmer Voice (MP3)."""

    def __init__(self, outputs_dir: Path) -> None:
        self.outputs_dir = outputs_dir
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._rv_lock = threading.Lock()
        self._rv_state: dict = {"running": False, "pct": 0, "msg": "Ready", "done_ids": [], "total": 0}
        self._active_proc: Optional[subprocess.Popen] = None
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


    def get_rv_status(self) -> dict:
        with self._rv_lock:
            return dict(self._rv_state)

    def start_remove_voice(self, jobs: List[dict]) -> dict:
        with self._rv_lock:
            if self._rv_state["running"]:
                return {"ok": False, "error": "Remove Voice already running."}
        valid = [j for j in (jobs or []) if j.get("input_path") and os.path.exists(j["input_path"])]
        if not valid:
            return {"ok": False, "error": "No video files in queue."}
        ffmpeg = _find_ffmpeg()
        if not ffmpeg:
            return {"ok": False, "error": "FFmpeg not found."}
        with self._rv_lock:
            self._rv_state = {"running": True, "pct": 2, "msg": f"Removing voice (0/{len(valid)})...", "done_ids": [], "total": len(valid)}

        def _rv_worker() -> None:
            import tempfile
            done_ids: List[str] = []
            last_eng = "UVR-MDX-NET Voc_FT"
            total = len(valid)
            for idx, job in enumerate(valid):
                jid = job["id"]
                stem = Path(job.get("filename") or jid).stem
                out_dir = self.outputs_dir / jid
                out_dir.mkdir(parents=True, exist_ok=True)
                dest_wav = out_dir / ".clean_bg.wav"
                with self._rv_lock:
                    self._rv_state["msg"] = f"Removing voice ({idx + 1}/{total}): {stem}..."
                    self._rv_state["pct"] = max(5, int((idx / total) * 95))
                tmp_dir = tempfile.mkdtemp(prefix="vs_rv_")
                try:
                    ok, eng_used = _inline_remove_voice_temp(ffmpeg, job["input_path"], str(dest_wav), tmp_dir)
                    last_eng = eng_used
                    if ok:
                        done_ids.append(jid)
                finally:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                with self._rv_lock:
                    self._rv_state["done_ids"] = list(done_ids)
            with self._rv_lock:
                self._rv_state["running"] = False
                self._rv_state["pct"] = 100
                self._rv_state["done_ids"] = list(done_ids)
                self._rv_state["msg"] = f"Voice removed ({len(done_ids)}/{total} files) [{last_eng}]"

        threading.Thread(target=_rv_worker, daemon=True).start()
        return {"ok": True}

    def cancel(self) -> dict:
        self._cancel.set()
        proc = self._active_proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        with self._lock:
            if self.state.get("running"):
                self.state["msg"] = "Stopping export..."
        return {"ok": True}

    def start_export(self, jobs: List[dict], cfg: dict) -> dict:
        with self._lock:
            if self.state.get("running"):
                return {"ok": False, "error": "Video export is already running."}
            valid = [j for j in jobs if j.get("input_path") and os.path.exists(j["input_path"])]
            if not valid:
                return {"ok": False, "error": "No valid video files found in queue."}
            self._cancel.clear()
            self.state = {
                "running": True,
                "pct": 2,
                "msg": f"Preparing {len(valid)} video(s)...",
                "ok": None,
                "outputs": [],
                "failed": 0,
            }

        def _worker() -> None:
            ffmpeg = _find_ffmpeg()
            ratio = cfg.get("aspect_ratio", "9:16")
            if ratio not in RESOLUTION_MAP:
                ratio = "9:16"
            res_key = str(cfg.get("resolution", "1080p")).lower()
            w, h = RESOLUTION_MAP[ratio].get(res_key, RESOLUTION_MAP[ratio]["1080p"])
            fps = 60 if int(cfg.get("fps", 30)) >= 60 else 30

            text_val = str(cfg.get("text") or "").strip()
            text_x = max(0.0, min(1.0, float(cfg.get("text_x", 0.5))))
            text_y = max(0.0, min(1.0, float(cfg.get("text_y", 0.82))))
            text_size = max(12, min(180, int(cfg.get("text_size", 42))))
            text_color = str(cfg.get("text_color") or "#ffffff")
            text_opacity = max(0.1, min(1.0, float(cfg.get("text_opacity", 1.0))))

            wm_val = str(cfg.get("watermark") or "").strip()
            wm_val2 = str(cfg.get("wm_text2") or "").strip()
            wm_x = max(0.0, min(1.0, float(cfg.get("wm_x", 0.5))))
            wm_y = max(0.0, min(1.0, float(cfg.get("wm_y", 0.10))))
            wm_size = max(12, min(140, int(cfg.get("wm_size", 28))))
            wm_color = str(cfg.get("wm_color") or "#000000")
            wm_stroke_color = str(cfg.get("wm_stroke_color") or "#ffffff")
            wm_color2 = str(cfg.get("wm_color2") or "#dc2626")
            wm_stroke_color2 = str(cfg.get("wm_stroke_color2") or "#ffffff")
            wm_stroke_w = max(0, min(10, int(cfg.get("wm_stroke_w", 3))))
            wm_opacity = max(0.08, min(1.0, float(cfg.get("wm_opacity", 1.0))))
            wm_anim = str(cfg.get("wm_anim") or "none").strip().lower()
            wm_anim_speed = max(0.2, min(3.0, float(cfg.get("wm_anim_speed", 1.0) or 1.0)))
            wm_runs = cfg.get("wm_runs") if isinstance(cfg.get("wm_runs"), list) else None
            wm_bg_enabled = bool(cfg.get("wm_bg_enabled", False))
            wm_bg_color = str(cfg.get("wm_bg_color") or "#000000")
            wm_bg_opacity = max(0.05, min(1.0, float(cfg.get("wm_bg_opacity", 0.65))))
            wm_glow_enabled = bool(cfg.get("wm_glow_enabled", False))
            wm_glow_color = str(cfg.get("wm_glow_color") or "#38bdf8")
            wm_glow_blur = max(2, min(35, int(cfg.get("wm_glow_blur", 12))))
            wm_shadow_enabled = bool(cfg.get("wm_shadow_enabled", False))
            wm_shadow_color = str(cfg.get("wm_shadow_color") or "#000000")
            wm_shadow_blur = max(1, min(25, int(cfg.get("wm_shadow_blur", 6))))
            text_anim = str(cfg.get("text_anim") or "none").strip().lower()
            text_anim_speed = max(0.2, min(3.0, float(cfg.get("text_anim_speed", 1.0) or 1.0)))
            img_anim = str(cfg.get("img_anim") or "none").strip().lower()
            img_anim_speed = max(0.2, min(3.0, float(cfg.get("img_anim_speed", 1.0) or 1.0)))
            remove_voice_flag = bool(cfg.get("remove_voice", False))

            font_path = str(cfg.get("font_path") or "").strip()
            font_opt = f":fontfile='{_escape_ffmpeg_path(font_path)}'" if (font_path and os.path.exists(font_path)) else ""
            font_name = Path(font_path).stem.replace("_", " ").strip() if font_path else ""

            img_path = str(cfg.get("image_path") or "").strip()
            has_img = bool(img_path and os.path.exists(img_path))
            img_x = max(0.0, min(1.0, float(cfg.get("image_x", 0.82))))
            img_y = max(0.0, min(1.0, float(cfg.get("image_y", 0.15))))
            img_scale = max(0.05, min(0.85, float(cfg.get("image_scale", 0.20))))
            img_opacity = max(0.05, min(1.0, float(cfg.get("image_opacity", 0.90))))

            # Connected tools: Subtitle SRT + AI Khmer Voice MP3
            burn_subs = bool(cfg.get("burn_subtitles", False))
            sub_source = str(cfg.get("subtitle_source") or "translated")
            sub_size = max(12, min(96, int(cfg.get("subtitle_size", 24))))
            sub_color = str(cfg.get("subtitle_color") or "#ffffff")
            sub_y = max(0.05, min(0.95, float(cfg.get("subtitle_y", 0.88))))

            audio_mode = str(cfg.get("audio_mode") or "mix_vol")
            orig_mix_vol = max(0.0, min(1.0, float(cfg.get("original_mix_vol", 0.18))))
            video_vol = max(0.0, min(2.0, float(cfg.get("video_vol", 1.0))))
            ai_audio_vol = max(0.0, min(2.0, float(cfg.get("ai_audio_vol", 1.0))))
            fit_mode = str(cfg.get("fit_mode") or "fit")
            video_zoom = max(1.0, min(2.5, float(cfg.get("video_zoom", 1.0))))
            flip_h = bool(cfg.get("flip_h", False))
            video_speed = max(0.5, min(2.0, float(cfg.get("video_speed", 1.0))))
            brightness = max(-0.5, min(0.5, float(cfg.get("brightness", 0.0))))
            contrast = max(0.5, min(2.0, float(cfg.get("contrast", 1.0))))
            saturation = max(0.0, min(2.0, float(cfg.get("saturation", 1.0))))
            blur_enabled = bool(cfg.get("blur_enabled", False))
            blur_x = max(0.0, min(1.0, float(cfg.get("blur_x", 0.5))))
            blur_y = max(0.0, min(1.0, float(cfg.get("blur_y", 0.86))))
            blur_w_pct = max(0.05, min(1.0, float(cfg.get("blur_w", 0.85))))
            blur_h_pct = max(0.03, min(0.6, float(cfg.get("blur_h", 0.12))))
            blur_strength = max(2, min(40, int(cfg.get("blur_strength", 18))))
            blur_color = str(cfg.get("blur_color") or "#0f172a")
            blur_opacity = max(0.0, min(0.95, float(cfg.get("blur_opacity", 0.22))))
            merge_all = bool(cfg.get("merge_all", True))
            out_format = str(cfg.get("out_format") or "mp4").lower()
            raw_exp_name = str(cfg.get("export_name") or "").strip()
            raw_exp_name = re.sub(r'[\\/:*?"<>|]+', '_', raw_exp_name).strip(" ._")
            export_base_name = raw_exp_name if raw_exp_name else "AI_Subtitle_Studio" 
            export_dir_raw = str(cfg.get("export_dir") or "").strip()
            if export_dir_raw:
                direct_save_dir = Path(export_dir_raw)
            else:
                v_home = Path.home() / "Videos"
                direct_save_dir = v_home if v_home.exists() else self.outputs_dir
            try:
                direct_save_dir.mkdir(parents=True, exist_ok=True)
            except Exception:
                direct_save_dir = self.outputs_dir
            if out_format not in ("mp4", "mov"):
                out_format = "mp4"
            codec = str(cfg.get("codec") or "h264").lower()
            bitrate_mbps = float(cfg.get("bitrate_mbps", 0) or 0)

            # Scale font size proportionally relative to 1080p height
            scale_ref = h / 1080.0
            scaled_text_px = max(14, int(round(text_size * scale_ref)))
            scaled_wm_px = max(12, int(round(wm_size * scale_ref)))
            scaled_sub_px = max(12, int(round(sub_size * scale_ref)))

            total = len(valid)
            outputs: List[dict] = []
            failed = 0
            seg_files: List[Path] = []
            merge_tmp_dir: Optional[Path] = None
            if merge_all and total > 1:
                merge_tmp_dir = Path(tempfile.gettempdir()) / f"aisub_merge_{uuid.uuid4().hex[:8]}"
                merge_tmp_dir.mkdir(parents=True, exist_ok=True)

            try:
                for idx, job in enumerate(valid):
                    if self._cancel.is_set():
                        break
                    jid = job["id"]
                    stem = Path(job["filename"]).stem
                    out_dir = self.outputs_dir / jid
                    out_dir.mkdir(parents=True, exist_ok=True)
                    if merge_tmp_dir is not None:
                        out_mp4 = merge_tmp_dir / f"seg_{idx:04d}.{out_format}"
                    else:
                        out_mp4 = out_dir / f"{stem}_{res_key}_{fps}fps.{out_format}"

                    tts_mp3 = out_dir / f"{stem}.mp3"
                    use_tts = (ai_audio_vol > 0.001) and tts_mp3.exists() and tts_mp3.stat().st_size > 0
                    want_inline_uvr = remove_voice_flag or audio_mode in ("tts_plus_uvr", "uvr_only")
                    cached_clean_bg = out_dir / ".clean_bg.wav"
                    inline_bg_wav = str(cached_clean_bg) if (cached_clean_bg.exists() and cached_clean_bg.stat().st_size > 0) else None
                    uvr_tmp_dir = None
                    if want_inline_uvr and not inline_bg_wav:
                        with self._lock:
                            self.state["msg"] = f"Removing voice ({idx + 1}/{total}): {stem}..."
                        import tempfile
                        uvr_tmp_dir = tempfile.mkdtemp(prefix="vs_uvr_")
                        cand_bg = os.path.join(uvr_tmp_dir, "clean_bg.wav")
                        rv_ok, _rv_eng = _inline_remove_voice_temp(ffmpeg, job["input_path"], cand_bg, uvr_tmp_dir)
                        if rv_ok:
                            inline_bg_wav = cand_bg
                    tmp_wm_ass = Path(tempfile.gettempdir()) / f"aisub_wm_{uuid.uuid4().hex[:8]}.ass"
                    has_dual_wm = False
                    wm_list = cfg.get("watermarks") if isinstance(cfg.get("watermarks"), list) else []
                    if wm_list:
                        has_dual_wm = _write_multi_wm_ass(tmp_wm_ass, w, h, wm_list, scale_ref)
                    elif wm_val or wm_val2:
                        scaled_stroke_w = max(0, int(round(wm_stroke_w * scale_ref)))
                        has_dual_wm = _write_dual_wm_ass(
                            tmp_wm_ass, w, h,
                            wm_val, wm_color, wm_stroke_color,
                            wm_val2, wm_color2, wm_stroke_color2,
                            font_name, scaled_wm_px, scaled_stroke_w,
                            wm_opacity, wm_x, wm_y,
                            anim=wm_anim, anim_speed=wm_anim_speed,
                            runs=wm_runs,
                            bg_enabled=wm_bg_enabled, bg_color=wm_bg_color, bg_opacity=wm_bg_opacity,
                            glow_enabled=wm_glow_enabled, glow_color=wm_glow_color, glow_blur=wm_glow_blur,
                            shadow_enabled=wm_shadow_enabled, shadow_color=wm_shadow_color, shadow_blur=wm_shadow_blur,
                        )
                    tmp_srt = Path(tempfile.gettempdir()) / f"aisub_srt_{uuid.uuid4().hex[:8]}.srt"
                    has_burn_srt = False
                    if burn_subs:
                        has_burn_srt = _write_temp_srt(job.get("segments") or [], tmp_srt, source=sub_source)

                    tags = [f"{w}x{h} {fps}fps"]
                    if has_burn_srt:
                        tags.append("SRT")
                    if use_tts:
                        tags.append("AI Voice")

                    with self._lock:
                        self.state["msg"] = f"Exporting ({idx + 1}/{total}): {stem} [{', '.join(tags)}]"
                        self.state["pct"] = max(2, int((idx / total) * 95))

                    inputs = ["-i", job["input_path"]]
                    next_in_idx = 1
                    img_in_idx = None
                    if has_img:
                        inputs += ["-i", img_path]
                        img_in_idx = next_in_idx
                        next_in_idx += 1
                    tts_in_idx = None
                    if use_tts:
                        inputs += ["-i", str(tts_mp3)]
                        tts_in_idx = next_in_idx
                        next_in_idx += 1
                    bg_in_idx = None
                    if inline_bg_wav:
                        inputs += ["-i", inline_bg_wav]
                        bg_in_idx = next_in_idx
                        next_in_idx += 1

                    # Build filter_complex video graph
                    fc_parts: List[str] = []
                    if video_zoom > 1.01:
                        zw = int(round(w * video_zoom))
                        zh = int(round(h * video_zoom))
                        # Ensure even dimensions for H.264
                        zw += zw % 2
                        zh += zh % 2
                        base_chain = [
                            f"scale={zw}:{zh}:force_original_aspect_ratio=increase",
                            f"crop={w}:{h}",
                        ]
                    elif fit_mode == "fill":
                        base_chain = [
                            f"scale={w}:{h}:force_original_aspect_ratio=increase",
                            f"crop={w}:{h}",
                        ]
                    else:
                        base_chain = [
                            f"scale={w}:{h}:force_original_aspect_ratio=decrease",
                            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black",
                        ]
                    if flip_h:
                        base_chain.append("hflip")
                    if abs(brightness) > 0.005 or abs(contrast - 1.0) > 0.005 or abs(saturation - 1.0) > 0.005:
                        base_chain.append(f"eq=brightness={brightness:.2f}:contrast={contrast:.2f}:saturation={saturation:.2f}")
                    if abs(video_speed - 1.0) > 0.01:
                        base_chain.append(f"setpts={1.0/video_speed:.4f}*PTS")
                    base_chain.extend([f"fps={fps}", "format=yuv420p"])
                    fc_parts.append(f"[0:v]{','.join(base_chain)}[base]")
                    cur_v = "[base]"

                    if blur_enabled:
                        bw = max(16, min(w, int(round(w * blur_w_pct))))
                        bh = max(12, min(h, int(round(h * blur_h_pct))))
                        bx = max(0, min(w - bw, int(round(w * blur_x - bw / 2))))
                        by = max(0, min(h - bh, int(round(h * blur_y - bh / 2))))
                        # Clamp boxblur radius safely to FFmpeg chroma limit
                        max_rad = max(2, min(bw, bh) // 4)
                        rad = max(2, min(blur_strength, max_rad))
                        fc_parts.append(
                            f"{cur_v}split[bmain][bsrc];"
                            f"[bsrc]crop={bw}:{bh}:{bx}:{by},boxblur={rad}:2" + (f",drawbox=x=0:y=0:w=iw:h=ih:color={_hex_to_ffmpeg_color(blur_color, blur_opacity)}:t=fill" if blur_opacity > 0.01 else "") + "[bpatch];"
                            f"[bmain][bpatch]overlay={bx}:{by}[withblur]"
                        )
                        cur_v = "[withblur]"

                    if has_img and img_in_idx is not None:
                        iw = max(24, int(round(w * img_scale)))
                        img_chain = [f"scale={iw}:-1", "format=rgba", f"colorchannelmixer=aa={img_opacity:.2f}"]
                        if img_anim == "spin":
                            spd_rad = 2.0944 * img_anim_speed
                            img_chain.append(f"rotate=a='{spd_rad:.4f}*t':c=none:ow=rotw(iw):oh=roth(ih)")
                        elif img_anim == "sway":
                            sw_freq = 2.618 * img_anim_speed
                            img_chain.append(f"rotate=a='0.22*sin({sw_freq:.4f}*t)':c=none:ow=rotw(iw):oh=roth(ih)")
                        fc_parts.append(f"[{img_in_idx}:v]{','.join(img_chain)}[ovrimg]")
                        bx = f"main_w*{img_x:.4f}-overlay_w/2"
                        by = f"main_h*{img_y:.4f}-overlay_h/2"
                        f_base = img_anim_speed
                        if img_anim == "float":
                            ox = f"max(0,min(main_w-overlay_w,{bx}))"
                            oy = f"max(0,min(main_h-overlay_h,{by}+{max(12, int(h*0.025))}*sin({2.0944*f_base:.4f}*t)))"
                        elif img_anim == "drift":
                            ox = f"max(0,min(main_w-overlay_w,{bx}+{max(18, int(w*0.05))}*sin({1.5708*f_base:.4f}*t)))"
                            oy = f"max(0,min(main_h-overlay_h,{by}))"
                        elif img_anim == "fly_lr":
                            period = max(0.8, 5.0 / f_base)
                            ox = f"-overlay_w+mod(t,{period:.3f})/{period:.3f}*(main_w+2*overlay_w)"
                            oy = f"max(0,min(main_h-overlay_h,{by}))"
                        elif img_anim == "bounce":
                            ox = f"max(0,min(main_w-overlay_w,{bx}))"
                            oy = f"max(0,min(main_h-overlay_h,{by}-abs(sin({3.1416*f_base:.4f}*t))*{max(14, int(h*0.032))}))"
                        elif img_anim == "orbit":
                            rx = max(14, int(w * 0.045))
                            ry = max(14, int(h * 0.028))
                            ox = f"max(0,min(main_w-overlay_w,{bx}+{rx}*cos({1.7952*f_base:.4f}*t)))"
                            oy = f"max(0,min(main_h-overlay_h,{by}+{ry}*sin({1.7952*f_base:.4f}*t)))"
                        else:
                            ox = f"max(0,min(main_w-overlay_w,{bx}))"
                            oy = f"max(0,min(main_h-overlay_h,{by}))"
                        fc_parts.append(f"{cur_v}[ovrimg]overlay=x='{ox}':y='{oy}'[withimg]")
                        cur_v = "[withimg]"

                    if has_burn_srt:
                        srt_esc = _escape_ffmpeg_path(str(tmp_srt))
                        ass_col = _hex_to_ass_color(sub_color)
                        margin_v = max(12, int(round((1.0 - sub_y) * h)))
                        style_parts = [
                            f"FontSize={scaled_sub_px}",
                            f"PrimaryColour={ass_col}",
                            "OutlineColour=&H00000000",
                            "BorderStyle=1",
                            "Outline=2",
                            "Shadow=1",
                            "Alignment=2",
                            f"MarginV={margin_v}",
                        ]
                        if font_name:
                            style_parts.insert(0, f"FontName={font_name}")
                        style_str = ",".join(style_parts)
                        fc_parts.append(f"{cur_v}subtitles='{srt_esc}':force_style='{style_str}'[withsub]")
                        cur_v = "[withsub]"

                    dt_chain: List[str] = []
                    if text_val:
                        tc = _hex_to_ffmpeg_color(text_color, text_opacity)
                        te = _escape_drawtext_text(text_val)
                        tbx = f"w*{text_x:.4f}-tw/2"
                        tby = f"h*{text_y:.4f}-th/2"
                        tf = text_anim_speed
                        if text_anim == "float":
                            tx = f"max(10,min(w-tw-10,{tbx}))"
                            ty = f"max(10,min(h-th-10,{tby}+{max(12, int(h*0.025))}*sin({2.0944*tf:.4f}*t)))"
                        elif text_anim == "drift":
                            tx = f"max(10,min(w-tw-10,{tbx}+{max(18, int(w*0.05))}*sin({1.5708*tf:.4f}*t)))"
                            ty = f"max(10,min(h-th-10,{tby}))"
                        elif text_anim == "fly_lr":
                            tp = max(0.8, 5.0 / tf)
                            tx = f"-tw+mod(t,{tp:.3f})/{tp:.3f}*(w+2*tw)"
                            ty = f"max(10,min(h-th-10,{tby}))"
                        elif text_anim == "bounce":
                            tx = f"max(10,min(w-tw-10,{tbx}))"
                            ty = f"max(10,min(h-th-10,{tby}-abs(sin({3.1416*tf:.4f}*t))*{max(14, int(h*0.032))}))"
                        elif text_anim == "orbit":
                            tx = f"max(10,min(w-tw-10,{tbx}+{max(14, int(w*0.045))}*cos({1.7952*tf:.4f}*t)))"
                            ty = f"max(10,min(h-th-10,{tby}+{max(14, int(h*0.028))}*sin({1.7952*tf:.4f}*t)))"
                        else:
                            tx = f"max(10,min(w-tw-10,{tbx}))"
                            ty = f"max(10,min(h-th-10,{tby}))"
                        dt_chain.append(
                            f"drawtext=text='{te}'{font_opt}:fontsize={scaled_text_px}:fontcolor={tc}"
                            f":box=1:boxcolor=black@0.35:boxborderw=8:x='{tx}':y='{ty}'"
                        )
                    if dt_chain:
                        fc_parts.append(f"{cur_v}{','.join(dt_chain)}[withtxt]")
                        cur_v = "[withtxt]"

                    if has_dual_wm:
                        wm_esc = _escape_ffmpeg_path(str(tmp_wm_ass))
                        fc_parts.append(f"{cur_v}ass='{wm_esc}'[outv]")
                        map_v = "[outv]"
                    else:
                        map_v = cur_v

                    # Audio mapping connected with AI Khmer Voice MP3 + speed sync
                    spd_filter = f"atempo={video_speed:.4f}" if abs(video_speed - 1.0) > 0.01 else ""
                    map_a = "0:a?"
                    if bg_in_idx is not None:
                        if use_tts and tts_in_idx is not None:
                            bg_v = video_vol if video_vol > 0.001 else 0.85
                            bg_f = f"volume={bg_v:.2f}" + (f",{spd_filter}" if spd_filter else "")
                            tts_f = f"volume={ai_audio_vol:.2f}" + (f",{spd_filter}" if spd_filter else "")
                            fc_parts.append(
                                f"[{bg_in_idx}:a]{bg_f}[bga];"
                                f"[{tts_in_idx}:a]{tts_f}[ttsa];"
                                f"[bga][ttsa]amix=inputs=2:duration=first:dropout_transition=2[outa]"
                            )
                            map_a = "[outa]"
                        else:
                            if spd_filter:
                                fc_parts.append(f"[{bg_in_idx}:a]{spd_filter}[outa]")
                                map_a = "[outa]"
                            else:
                                map_a = f"{bg_in_idx}:a"
                    elif use_tts and tts_in_idx is not None:
                        has_orig = _has_audio_stream(job["input_path"])
                        if video_vol > 0.001 and has_orig:
                            orig_f = f"volume={video_vol:.2f}" + (f",{spd_filter}" if spd_filter else "")
                            tts_f = f"volume={ai_audio_vol:.2f}" + (f",{spd_filter}" if spd_filter else "")
                            fc_parts.append(
                                f"[0:a]{orig_f}[origa];"
                                f"[{tts_in_idx}:a]{tts_f}[ttsa];"
                                f"[origa][ttsa]amix=inputs=2:duration=first:dropout_transition=2[outa]"
                            )
                            map_a = "[outa]"
                        else:
                            tts_f = f"volume={ai_audio_vol:.2f}" + (f",{spd_filter}" if spd_filter else "")
                            fc_parts.append(f"[{tts_in_idx}:a]{tts_f}[outa]")
                            map_a = "[outa]"
                    elif _has_audio_stream(job["input_path"]):
                        if video_vol <= 0.001:
                            fc_parts.append(f"[0:a]volume=0.0[outa]")
                            map_a = "[outa]"
                        elif abs(video_vol - 1.0) > 0.01 or spd_filter:
                            parts_a = []
                            if abs(video_vol - 1.0) > 0.01:
                                parts_a.append(f"volume={video_vol:.2f}")
                            if spd_filter:
                                parts_a.append(spd_filter)
                            fc_parts.append(f"[0:a]{','.join(parts_a)}[outa]")
                            map_a = "[outa]"

                    cmd = [
                        ffmpeg,
                        "-y",
                        *inputs,
                        "-filter_complex",
                        ";".join(fc_parts),
                        "-map",
                        map_v,
                        "-map",
                        map_a,
                        *(
                            [
                                "-c:v", "libx265" if codec == "h265" else "libx264",
                                "-preset", "veryfast",
                                *(
                                    ["-b:v", f"{bitrate_mbps:.2f}M", "-maxrate", f"{bitrate_mbps*1.25:.2f}M", "-bufsize", f"{bitrate_mbps*2.0:.2f}M"]
                                    if bitrate_mbps > 0.1
                                    else ["-crf", "22" if codec == "h265" else "20"]
                                ),
                                *(["-tag:v", "hvc1"] if codec == "h265" else []),
                            ]
                        ),
                        "-c:a",
                        "aac",
                        "-ar",
                        "44100",
                        "-ac",
                        "2",
                        "-b:a",
                        "128k",
                        "-movflags",
                        "+faststart",
                        str(out_mp4),
                    ]
                    try:
                        proc = subprocess.Popen(
                            cmd,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE,
                            creationflags=NO_WINDOW,
                        )
                        self._active_proc = proc
                        _, stderr_bytes = proc.communicate()
                        self._active_proc = None
                    finally:
                        for _tmpf in (tmp_srt, tmp_wm_ass):
                            if _tmpf and _tmpf.exists():
                                try:
                                    _tmpf.unlink()
                                except Exception:
                                    pass
                        if uvr_tmp_dir and os.path.exists(uvr_tmp_dir):
                            try:
                                shutil.rmtree(uvr_tmp_dir, ignore_errors=True)
                            except Exception:
                                pass

                    if self._cancel.is_set():
                        break
                    if proc.returncode == 0 and out_mp4.exists() and out_mp4.stat().st_size > 0:
                        if merge_tmp_dir is not None:
                            seg_files.append(out_mp4)
                        else:
                            final_dest = _unique_dest_path(direct_save_dir, f"{export_base_name}.{out_format}")
                            try:
                                if out_mp4.resolve() != final_dest.resolve():
                                    shutil.copy2(str(out_mp4), str(final_dest))
                            except Exception as _ce:
                                logger.warning("Direct copy failed: %s", _ce)
                                final_dest = out_mp4
                            outputs.append({
                                "job_id": jid,
                                "name": final_dest.name,
                                "saved_path": str(final_dest),
                                "url": f"/api/video/download/{jid}?t={uuid.uuid4().hex[:6]}",
                            })
                    else:
                        failed += 1
                        err_snip = (stderr_bytes or b"").decode("utf-8", errors="ignore")[-300:]
                        logger.warning("Video export failed for %s: %s", stem, err_snip)

                if not self._cancel.is_set() and merge_tmp_dir is not None and seg_files:
                    with self._lock:
                        self.state["msg"] = f"Merging {len(seg_files)} video(s) into 1 continuous MP4..."
                        self.state["pct"] = 96
                    merged_mp4 = _unique_dest_path(direct_save_dir, f"{export_base_name}.{out_format}")
                    merged_name = merged_mp4.name
                    concat_txt = merge_tmp_dir / "concat_list.txt"
                    lines = []
                    for sf in seg_files:
                        sp = str(sf.resolve()).replace("\\", "/").replace("'", "'\\''")
                        lines.append(f"file '{sp}'")
                    concat_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
                    c_proc = subprocess.run(
                        [
                            ffmpeg,
                            "-y",
                            "-f",
                            "concat",
                            "-safe",
                            "0",
                            "-i",
                            str(concat_txt),
                            "-c",
                            "copy",
                            "-movflags",
                            "+faststart",
                            str(merged_mp4),
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                        creationflags=NO_WINDOW,
                    )
                    if c_proc.returncode == 0 and merged_mp4.exists() and merged_mp4.stat().st_size > 0:
                        final_merged = _unique_dest_path(direct_save_dir, merged_name)
                        try:
                            if merged_mp4.resolve() != final_merged.resolve():
                                shutil.copy2(str(merged_mp4), str(final_merged))
                        except Exception as _ce:
                            logger.warning("Direct merged copy failed: %s", _ce)
                            final_merged = merged_mp4
                        outputs = [{
                            "job_id": "_video_merged",
                            "name": final_merged.name,
                            "saved_path": str(final_merged),
                            "url": f"/api/video/download-merged?t={uuid.uuid4().hex[:6]}",
                        }]
                    else:
                        err_c = (c_proc.stderr or b"").decode("utf-8", errors="ignore")[-300:]
                        logger.warning("FFmpeg concat failed: %s", err_c)
                    # Clean up temporary segment files
                    try:
                        shutil.rmtree(merge_tmp_dir, ignore_errors=True)
                    except Exception:
                        pass

                if merge_tmp_dir is not None and merge_tmp_dir.exists():
                    try:
                        shutil.rmtree(merge_tmp_dir, ignore_errors=True)
                    except Exception:
                        pass

                with self._lock:
                    if self._cancel.is_set():
                        self.state = {
                            "running": False,
                            "pct": self.state.get("pct", 0),
                            "msg": f"Stopped by user ({len(outputs)}/{total} exported).",
                            "ok": False,
                            "outputs": outputs,
                            "failed": failed,
                        }
                    elif not outputs:
                        self.state = {
                            "running": False,
                            "pct": 0,
                            "msg": "Export failed. Check video files or ffmpeg.",
                            "ok": False,
                            "outputs": [],
                            "failed": failed,
                        }
                    else:
                        extra = f" ({failed} failed)" if failed else ""
                        self.state = {
                            "running": False,
                            "pct": 100,
                            "msg": f"Done! Exported {len(outputs)}/{total} video(s) [{w}x{h} {fps}fps]{extra}.",
                            "ok": True,
                            "outputs": outputs,
                            "failed": failed,
                        }
            except Exception as exc:
                logger.exception("Video batch export error: %s", exc)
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
