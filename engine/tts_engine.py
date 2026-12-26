from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

logger = logging.getLogger("ai_subtitle_studio.tts")

SAMPLE_RATE = 24000
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

EDGE_VOICES: Dict[str, Tuple[str, float, int]] = {
    "ស្ត្រី — ស្រីមុំ (ធម្មតា)": ("km-KH-SreymomNeural", 1.00, 0),
    "បុរស — ពិសិដ្ឋ (ធម្មតា)": ("km-KH-PisethNeural", 1.00, 0),
}

GEMINI_STYLES: Dict[str, str] = {
    "យុវវ័យ រស់រវើក/ពីរោះ (Youthful)": "youthful, warm, cheerful, natural conversational tone",
    "ធម្មជាតិ សុភាព (Natural)": "natural, warm, friendly and clear",
    "និទានរឿង ស្រទន់ (Storyteller)": "gentle, expressive, warm storytelling tone",
    "អ្នកអានព័ត៌មាន ច្បាស់ម៉ឺងម៉ាត់ (News Anchor)": "professional news anchor, clear, authoritative, steady broadcast tone",
    "ផ្សាយពាណិជ្ជកម្ម / YouTube (Energetic)": "energetic, bright, engaging presenter",
    "ស្ងប់ស្ងាត់ ថ្នមៗ (Calm)": "calm, soft, soothing and relaxed",
}

GEMINI_VOICES: Dict[str, str] = {
    "ស្ត្រី — ណារ័ត្ន (Leda • យុវវ័យ/ស្រួយពីរោះ)": "Leda",
    "ស្ត្រី — ស្រីល័ក្ខ (Zephyr • យុវវ័យ/ស្រស់ថ្លា)": "Zephyr",
    "ស្ត្រី — ចិត្ត្រា (Aoede • ភ្លឺថ្លា/រស់រវើក)": "Aoede",
    "បុរស — តារា (Puck • យុវវ័យ/រស់រវើក)": "Puck",
    "បុរស — វិសាល (Achird • យុវវ័យ/រាក់ទាក់)": "Achird",
    "ស្ត្រី — សុភា (Kore • សុភាព/ម៉ឺងម៉ាត់)": "Kore",
    "ស្ត្រី — កញ្ញា (Callirrhoe • រួសរាយ/ធម្មតា)": "Callirrhoe",
    "ស្ត្រី — ម៉ាលី (Autonoe • ភ្លឺថ្លា/ច្បាស់)": "Autonoe",
    "ស្ត្រី — ដាលីន (Despina • រលូន/ទន់ភ្លន់)": "Despina",
    "ស្ត្រី — ស្រីពៅ (Erinome • ច្បាស់/សុភាព)": "Erinome",
    "ស្ត្រី — រតនា (Laomedeia • រស់រវើក/រីករាយ)": "Laomedeia",
    "ស្ត្រី — សុវណ្ណា (Achernar • ស្រទន់/ថ្នមៗ)": "Achernar",
    "ស្ត្រី — ចន្ធូ (Gacrux • ចាស់ទុំ/សុខុម)": "Gacrux",
    "ស្ត្រី — បុប្ផា (Vindemiatrix • ទន់ភ្លន់/និទានរឿង)": "Vindemiatrix",
    "ស្ត្រី — នារី (Sulafat • កក់ក្ដៅ/ធម្មជាតិ)": "Sulafat",
    "ស្ត្រី — ធីតា (Pulcherrima • ច្បាស់លាស់/ព័ត៌មាន)": "Pulcherrima",
    "បុរស — វុទ្ធី (Charon • សុខុម/និទានរឿង)": "Charon",
    "បុរស — រិទ្ធី (Fenrir • មាំ/សកម្ម)": "Fenrir",
    "បុរស — សម្បត្តិ (Orus • ម៉ឺងម៉ាត់/ច្បាស់)": "Orus",
    "បុរស — សុខា (Enceladus • ស្រទន់/ជិតស្និទ្ធ)": "Enceladus",
    "បុរស — បូរី (Iapetus • ច្បាស់/ធម្មតា)": "Iapetus",
    "បុរស — ពិសាល (Umbriel • រួសរាយ/ធូរស្បើយ)": "Umbriel",
    "បុរស — ភារម្យ (Algieba • រលូន/ទន់)": "Algieba",
    "បុរស — សុវណ្ណ (Algenib • គ្រលរ/ធ្ងន់ធម្មជាតិ)": "Algenib",
    "បុរស — ឧត្តម (Rasalgethi • អ្នកអានព័ត៌មាន/ច្បាស់)": "Rasalgethi",
    "បុរស — វិបុល (Alnilam • ម៉ឺងម៉ាត់/នឹងនរ)": "Alnilam",
    "បុរស — ចំរើន (Schedar • ស្មើ/សុភាព)": "Schedar",
    "បុរស — សារ៉ាត់ (Zubenelgenubi • សាមញ្ញ/ធម្មជាតិ)": "Zubenelgenubi",
    "បុរស — មករា (Sadachbia • រស់រវើក/សកម្ម)": "Sadachbia",
    "បុរស — បញ្ញា (Sadaltager • ចំណេះដឹង/សុខុម)": "Sadaltager",
}

GEMINI_VOICE_MAP = {
    "km-KH-SreymomNeural": "Leda",
    "km-KH-PisethNeural": "Puck",
}

SRT_TS_RE = re.compile(
    r"^\s*(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})(?:\s+.*)?$"
)


def _find_ffmpeg() -> str:
    bin_path = shutil.which("ffmpeg")
    if bin_path:
        return bin_path
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def _find_ffprobe() -> str:
    return shutil.which("ffprobe") or "ffprobe"


def clean_speakable_text(text: str) -> str:
    text = re.sub(r"[\u200b-\u200f\ufeff]", "", text or "")
    text = re.sub(r"[♪♫★☆•]+", " ", text)
    text = re.sub(r"^\s*[-–—]+\s*", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def has_speakable_text(text: str) -> bool:
    return any(ch.isalnum() and ch != "\u17d7" for ch in (text or ""))


def is_srt_content(text: str) -> bool:
    return bool(
        re.search(
            r"^\s*\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}",
            text or "",
            re.MULTILINE,
        )
    )


def time_to_ms(t_str: str) -> int:
    t_str = t_str.strip().replace(",", ".")
    h, m, s = t_str.split(":")
    return int((int(h) * 3600 + int(m) * 60 + float(s)) * 1000)


def parse_srt_text(content: str) -> Tuple[List[Tuple[int, int, str]], int]:
    entries: List[Tuple[int, int, str]] = []
    max_end_ms = 0
    cur_start: Optional[int] = None
    cur_end: Optional[int] = None
    cur_lines: List[str] = []

    def flush() -> None:
        nonlocal max_end_ms
        if cur_start is None or cur_end is None:
            return
        if cur_end > max_end_ms:
            max_end_ms = cur_end
        text = " ".join(l.strip() for l in cur_lines if l.strip()).strip()
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"\{[^}]+\}", "", text)
        cleaned = clean_speakable_text(text)
        if cleaned and has_speakable_text(cleaned):
            entries.append((cur_start, cur_end, cleaned))

    for raw_line in (content or "").splitlines():
        m = SRT_TS_RE.match(raw_line)
        if m:
            flush()
            cur_start = time_to_ms(m.group(1))
            cur_end = time_to_ms(m.group(2))
            cur_lines = []
        elif cur_start is not None:
            if raw_line.strip() == "":
                flush()
                cur_start = None
                cur_end = None
                cur_lines = []
            else:
                cur_lines.append(raw_line)
    flush()
    return entries, max_end_ms


def split_text(text: str, max_chars: int = 2500) -> List[str]:
    text = (text or "").strip()
    if not text:
        return []
    chunks: List[str] = []
    while len(text) > max_chars:
        cut_index = text.rfind("។", 0, max_chars)
        if cut_index == -1:
            cut_index = text.rfind("\n", 0, max_chars)
        if cut_index == -1:
            cut_index = text.rfind(" ", 0, max_chars)
        if cut_index <= 0:
            cut_index = max_chars
        else:
            cut_index += 1
        chunk = text[:cut_index].strip()
        if chunk:
            chunks.append(chunk)
        text = text[cut_index:].strip()
    if text:
        chunks.append(text)
    return chunks


def get_duration_ms(path: str) -> int:
    try:
        with open(path, "rb") as f:
            data = f.read()
        n = len(data)
        pos = 0
        if n >= 10 and data[:3] == b"ID3":
            tag_size = (
                ((data[6] & 0x7F) << 21)
                | ((data[7] & 0x7F) << 14)
                | ((data[8] & 0x7F) << 7)
                | (data[9] & 0x7F)
            )
            pos = 10 + tag_size
        sr_table = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
        br_v1_l3 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0)
        br_v2_l3 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0)
        total_sec = 0.0
        while pos + 4 <= n:
            if data[pos] == 0xFF and (data[pos + 1] & 0xE0) == 0xE0:
                b1, b2 = data[pos + 1], data[pos + 2]
                ver = (b1 >> 3) & 0x03
                layer = (b1 >> 1) & 0x03
                br_idx = (b2 >> 4) & 0x0F
                sr_idx = (b2 >> 2) & 0x03
                pad = (b2 >> 1) & 0x01
                if ver in sr_table and layer == 1 and 0 < br_idx < 15 and sr_idx < 3:
                    sr = sr_table[ver][sr_idx]
                    if ver == 3:
                        br = br_v1_l3[br_idx] * 1000
                        samples = 1152
                        frame_len = (144 * br) // sr + pad
                    else:
                        br = br_v2_l3[br_idx] * 1000
                        samples = 576
                        frame_len = (72 * br) // sr + pad
                    if frame_len > 4 and pos + frame_len <= n:
                        total_sec += samples / sr
                        pos += frame_len
                        continue
            pos += 1
        if total_sec > 0.0:
            return int(total_sec * 1000)
    except Exception:
        pass
    try:
        import av  # type: ignore

        with av.open(path) as container:
            if container.duration:
                return int(float(container.duration) / 1000.0)
    except Exception:
        pass
    res = subprocess.run(
        [_find_ffprobe(), "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True,
        text=True,
        check=True,
        creationflags=NO_WINDOW,
    )
    return int(float(res.stdout.strip()) * 1000)


def apply_pitch_and_speed(input_path: str, output_path: str, speed_factor: float = 1.0, pitch_factor: float = 1.0) -> None:
    filters: List[str] = []
    if abs(pitch_factor - 1.0) > 0.01:
        new_sr = int(SAMPLE_RATE * pitch_factor)
        filters.append(f"asetrate={new_sr}")
        filters.append(f"aresample={SAMPLE_RATE}")
    tempo = speed_factor / pitch_factor
    while tempo > 2.0:
        filters.append("atempo=2.0")
        tempo /= 2.0
    while tempo < 0.5:
        filters.append("atempo=0.5")
        tempo /= 0.5
    if abs(tempo - 1.0) > 0.01:
        filters.append(f"atempo={tempo:.4f}")
    if not filters:
        shutil.copy(input_path, output_path)
        return
    subprocess.run(
        [_find_ffmpeg(), "-y", "-i", input_path, "-filter:a", ",".join(filters), "-acodec", "libmp3lame", "-b:a", "48k", output_path],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
        creationflags=NO_WINDOW,
    )


def concat_mp3_files(file_list: List[str], output_path: str, volume_factor: float = 1.0) -> None:
    list_path = output_path + ".txt"
    with open(list_path, "w", encoding="utf-8") as f:
        for item in file_list:
            safe_p = item.replace("\\", "/").replace("'", "'\\''")
            f.write(f"file '{safe_p}'\n")
    cmd = [_find_ffmpeg(), "-y", "-f", "concat", "-safe", "0", "-i", list_path]
    if abs(volume_factor - 1.0) > 0.01:
        cmd += ["-filter:a", f"volume={volume_factor:.2f},alimiter=limit=0.95"]
    if total_end_ms > 0:
        cmd += ["-t", f"{total_end_ms / 1000.0:.6f}"]
    cmd += ["-acodec", "libmp3lame", "-b:a", "64k", "-write_xing", "0", "-id3v2_version", "0", output_path]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, creationflags=NO_WINDOW)
    try:
        os.remove(list_path)
    except Exception:
        pass


def _ms_to_pcm_bytes(ms: float) -> int:
    return int(round(ms * SAMPLE_RATE / 1000.0)) * 2


def _decode_to_pcm(path: str) -> bytes:
    res = subprocess.run(
        [_find_ffmpeg(), "-v", "error", "-i", path, "-f", "s16le", "-ar", str(SAMPLE_RATE), "-ac", "1", "-"],
        capture_output=True,
        check=True,
        creationflags=NO_WINDOW,
    )
    return res.stdout


def render_timeline_mp3(items: List[Tuple[int, str, Optional[int]]], total_end_ms: int, output_path: str, volume_factor: float = 1.0) -> int:
    """Places every clip at its exact millisecond timestamp, pads gaps with silence up to total_end_ms, and encodes once."""
    cmd = [_find_ffmpeg(), "-y", "-f", "s16le", "-ar", str(SAMPLE_RATE), "-ac", "1", "-i", "pipe:0"]
    if abs(volume_factor - 1.0) > 0.01:
        cmd += ["-filter:a", f"volume={volume_factor:.2f},alimiter=limit=0.95"]
    cmd += ["-acodec", "libmp3lame", "-b:a", "64k", output_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    written = 0

    def write_silence(n_bytes: int) -> None:
        nonlocal written
        block = b"\x00" * 1048576
        while n_bytes > 0:
            n = min(n_bytes, len(block))
            proc.stdin.write(block[:n])
            written += n
            n_bytes -= n

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            pcm_list = list(pool.map(lambda it: _decode_to_pcm(it[1]), items))
        final_len = _ms_to_pcm_bytes(total_end_ms) if total_end_ms > 0 else 0
        for (start_ms, _path, max_ms), pcm in zip(items, pcm_list):
            target = _ms_to_pcm_bytes(start_ms)
            if final_len > 0 and target >= final_len:
                break
            if target > written:
                write_silence(target - written)
            if max_ms is not None:
                pcm = pcm[: _ms_to_pcm_bytes(max_ms)]
            if final_len > 0 and written + len(pcm) > final_len:
                pcm = pcm[: max(0, final_len - written)]
            if pcm:
                proc.stdin.write(pcm)
                written += len(pcm)
        if final_len > written:
            write_silence(final_len - written)
        proc.stdin.close()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
        raise
    if proc.wait() != 0:
        raise RuntimeError("Audio encode failed")
    return int(written * 1000 / (SAMPLE_RATE * 2))


async def synth_edge_with_retry(text: str, voice: str, rate_str: str, out_path: str, retries: int = 3, timeout_s: float = 12.0) -> bool:
    import edge_tts  # type: ignore

    cleaned = clean_speakable_text(text)
    if not has_speakable_text(cleaned):
        return False
    for attempt in range(retries):
        txt_try = cleaned
        r_try = rate_str
        if attempt >= 1:
            txt_try = "".join(
                ch if (ch.isalnum() or ch.isspace() or ch in "'’-,." or "\u17b6" <= ch <= "\u17dd") else " "
                for ch in cleaned
            )
            txt_try = re.sub(r"\s+", " ", txt_try).strip()
            if not txt_try:
                return False
            r_try = "+0%"
        try:
            communicate = edge_tts.Communicate(txt_try, voice, rate=r_try)
            await asyncio.wait_for(communicate.save(out_path), timeout=timeout_s)
            if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                return True
        except Exception as exc:
            logger.debug("Edge TTS retry %d failed: %s", attempt + 1, exc)
            await asyncio.sleep(0.35 * (attempt + 1))
    return False


async def synth_azure_with_retry(
    text: str, voice: str, rate_str: str, out_path: str, api_key: str, region: str, retries: int = 3
) -> bool:
    import aiohttp  # type: ignore

    cleaned = clean_speakable_text(text)
    if not has_speakable_text(cleaned):
        return False
    url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    headers = {
        "Ocp-Apim-Subscription-Key": api_key,
        "Content-Type": "application/ssml+xml",
        "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
        "User-Agent": "AISubtitleStudioTTS",
    }
    ssml = (
        f"<speak version='1.0' xml:lang='km-KH'>"
        f"<voice xml:lang='km-KH' name='{voice}'>"
        f"<prosody rate='{rate_str}'>{xml_escape(cleaned)}</prosody>"
        f"</voice></speak>"
    )
    timeout = aiohttp.ClientTimeout(connect=15, sock_read=90, total=105)
    for attempt in range(retries):
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(url, headers=headers, data=ssml.encode("utf-8")) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        if data:
                            with open(out_path, "wb") as f:
                                f.write(data)
                            return True
                    elif resp.status in (401, 403):
                        raise ValueError("Azure API Key ឬ Region មិនត្រឹមត្រូវ (HTTP 401/403)")
        except ValueError:
            raise
        except Exception as exc:
            logger.debug("Azure TTS retry %d failed: %s", attempt + 1, exc)
            await asyncio.sleep(1.0 * (attempt + 1))
    return False


async def synth_gemini_with_retry(
    text: str,
    voice: str,
    out_path: str,
    gemini_key: str,
    style_prompt: str = "",
    retries: int = 6,
    on_retry: Optional[Callable[[str], None]] = None,
    pace_state: Optional[dict] = None,
    allow_skip: bool = False,
) -> bool:
    import aiohttp  # type: ignore

    cleaned = clean_speakable_text(text)
    if not has_speakable_text(cleaned):
        return False
    g_voice = voice if voice in GEMINI_VOICES.values() else GEMINI_VOICE_MAP.get(voice, "Leda")
    url_v38 = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash-tts:generateContent"
    url_v25 = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-preview-tts:generateContent"
    url = url_v38
    headers = {"x-goog-api-key": gemini_key, "Content-Type": "application/json"}
    part: dict = {"text": cleaned}
    if style_prompt:
        part["speechMetadata"] = {"style": style_prompt}
    payload_v38 = {
        "contents": [{"role": "user", "parts": [part]}],
        "generationConfig": {
            "temperature": 0.0,
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"voice": g_voice}},
        },
    }
    payload_legacy = {
        "contents": [{"parts": [{"text": cleaned}]}],
        "generationConfig": {
            "temperature": 0.0,
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": g_voice}}},
        },
    }
    payload = payload_v38
    last_err = ""
    timeout = aiohttp.ClientTimeout(total=25)
    for attempt in range(retries):
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(url, headers=headers, json=payload) as resp:
                    if resp.status == 200:
                        res = await resp.json()
                        parts = res.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                        for p in parts:
                            inline = p.get("inlineData")
                            if inline and inline.get("data"):
                                raw_bytes = base64.b64decode(inline["data"])
                                mime = inline.get("mimeType", "").lower()
                                raw_tmp = out_path + (".wav" if "wav" in mime else ".pcm")
                                with open(raw_tmp, "wb") as f:
                                    f.write(raw_bytes)
                                ffmpeg_bin = _find_ffmpeg()
                                if "wav" in mime:
                                    cmd = [ffmpeg_bin, "-y", "-i", raw_tmp, "-acodec", "libmp3lame", "-b:a", "48k", out_path]
                                else:
                                    cmd = [ffmpeg_bin, "-y", "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", raw_tmp, "-acodec", "libmp3lame", "-b:a", "48k", out_path]
                                await asyncio.to_thread(
                                    subprocess.run, cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, creationflags=NO_WINDOW
                                )
                                if os.path.exists(raw_tmp):
                                    os.remove(raw_tmp)
                                return os.path.exists(out_path) and os.path.getsize(out_path) > 0
                        if url == url_v38:
                            url = url_v25
                            payload = payload_legacy
                            continue
                        if allow_skip:
                            return False
                        last_err = "Gemini មិនបានបញ្ជូនសំឡេងត្រឡប់មកវិញទេ"
                    elif resp.status in (400, 404) and url == url_v38:
                        url = url_v25
                        payload = payload_legacy
                        continue
                    elif resp.status == 429:
                        err_body = await resp.text()
                        if pace_state is not None:
                            pace_state["delay"] = max(pace_state.get("delay", 0.0), 6.5)
                        if "PerDay" in err_body or "RequestsPerDay" in err_body:
                            raise ValueError("Gemini អស់កូតាប្រចាំថ្ងៃហើយ (HTTP 429) — សូមប្រើ Edge TTS ឬ Azure")
                        if url == url_v38:
                            url = url_v25
                            payload = payload_legacy
                            continue
                        wait_s = min(35.0, 6.0 * (attempt + 1))
                        ra = resp.headers.get("Retry-After", "")
                        if ra.isdigit():
                            wait_s = min(45.0, max(wait_s, float(ra) + 1.0))
                        last_err = "Gemini ជាប់កំណត់ល្បឿន (HTTP 429)"
                        if on_retry:
                            on_retry(f"Rate limited — retrying in {int(wait_s)}s...")
                        await asyncio.sleep(wait_s)
                        continue
                    elif resp.status in (400, 401, 403, 404):
                        err_txt = await resp.text()
                        raise ValueError(f"Gemini API Key មានបញ្ហា ({resp.status}): {err_txt[:150]}")
                    else:
                        last_err = f"Gemini HTTP {resp.status}"
                        await asyncio.sleep(1.5 * (attempt + 1))
        except ValueError:
            raise
        except (asyncio.TimeoutError, TimeoutError):
            if url == url_v38:
                url = url_v25
                payload = payload_legacy
                continue
            last_err = "Gemini Timeout — សូមព្យាយាមម្ដងទៀត"
            await asyncio.sleep(2.0 * (attempt + 1))
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
            await asyncio.sleep(1.5 * (attempt + 1))
    if last_err:
        raise ValueError(last_err)
    return False


async def synth_tts(
    text: str,
    voice: str,
    rate_str: str,
    out_path: str,
    engine: str = "edge",
    api_key: str = "",
    region: str = "southeastasia",
    style_prompt: str = "",
    on_retry: Optional[Callable[[str], None]] = None,
    pace_state: Optional[dict] = None,
    allow_skip: bool = False,
) -> bool:
    if engine == "azure":
        return await synth_azure_with_retry(text, voice, rate_str, out_path, api_key, region)
    if engine == "gemini":
        return await synth_gemini_with_retry(
            text, voice, out_path, api_key, style_prompt=style_prompt, on_retry=on_retry, pace_state=pace_state, allow_skip=allow_skip
        )
    r_cnt = 2 if allow_skip else 3
    t_out = 9.0 if allow_skip else 12.0
    return await synth_edge_with_retry(text, voice, rate_str, out_path, retries=r_cnt, timeout_s=t_out)


def verify_tts_keys(azure_key: str, azure_region: str, gemini_key: str) -> dict:
    az_k = (azure_key or "").strip()
    az_r = (azure_region or "").strip() or "southeastasia"
    gm_k = (gemini_key or "").strip()

    async def _verify() -> List[str]:
        import aiohttp  # type: ignore

        errors: List[str] = []
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            if az_k:
                if az_k.startswith(("AIza", "AQ.")):
                    errors.append("ប្រអប់ Azure Key មិនត្រូវដាក់ Gemini Key (AIza.../AQ....) ទេ!")
                else:
                    try:
                        url = f"https://{az_r}.api.cognitive.microsoft.com/sts/v1.0/issueToken"
                        async with session.post(url, headers={"Ocp-Apim-Subscription-Key": az_k}) as resp:
                            if resp.status != 200:
                                errors.append(f"Azure Key ឬ Region មិនត្រឹមត្រូវ (HTTP {resp.status})")
                    except Exception as e:
                        errors.append(f"មិនអាចតភ្ជាប់ Azure បានទេ ({type(e).__name__})")
            if gm_k:
                if not gm_k.startswith(("AIza", "AQ.")):
                    errors.append("Gemini API Key ត្រូវតែផ្តើមដោយ 'AQ.' ឬ 'AIza...'!")
                else:
                    try:
                        url = "https://generativelanguage.googleapis.com/v1beta/models"
                        async with session.get(url, headers={"x-goog-api-key": gm_k}) as resp:
                            if resp.status != 200:
                                errors.append(f"Gemini API Key មិនត្រឹមត្រូវ (HTTP {resp.status})")
                    except Exception as e:
                        errors.append(f"មិនអាចតភ្ជាប់ Gemini បានទេ ({type(e).__name__})")
        return errors

    errs = asyncio.run(_verify())
    if errs:
        return {"ok": False, "errors": errs}
    return {"ok": True, "has_azure": bool(az_k), "has_gemini": bool(gm_k)}


class KhmerTTSManager:
    """Thread-safe batch & single-text Khmer AI TTS manager integrated with AI Subtitle Studio."""

    def __init__(self, outputs_dir: Path) -> None:
        self.outputs_dir = outputs_dir
        self._lock = threading.Lock()
        self._batch_cancel = threading.Event()
        self._text_cancel = threading.Event()
        self._deleted_job_ids: set = set()
        self._job_exists_fn = None
        self.batch_state: dict = {
            "running": False,
            "pct": 0,
            "msg": "Ready",
            "ok": None,
            "code": "",
            "outputs": [],
            "skipped": 0,
        }
        self.text_state: dict = {
            "running": False,
            "pct": 0,
            "msg": "Ready",
            "ok": None,
            "audio_url": "",
            "output_path": "",
        }

    def cancel_batch(self) -> dict:
        self._batch_cancel.set()
        with self._lock:
            if self.batch_state.get("running"):
                self.batch_state["msg"] = "Stopping..."
        return {"ok": True}

    def cancel_job_ids(self, job_ids: List[str]) -> None:
        if not job_ids:
            return
        with self._lock:
            for jid in job_ids:
                if jid:
                    self._deleted_job_ids.add(str(jid))

    def cancel_text(self) -> dict:
        self._text_cancel.set()
        with self._lock:
            if self.text_state.get("running"):
                self.text_state["msg"] = "Stopping..."
        return {"ok": True}

    def get_status(self) -> dict:
        with self._lock:
            return {
                "batch": dict(self.batch_state),
                "text": {k: v for k, v in self.text_state.items() if k != "output_path"},
            }

    def start_batch_jobs(
        self,
        jobs: List[dict],
        engine: str,
        voice_label: str,
        gemini_style: str,
        speed_adj: int,
        pitch_adj: int,
        volume_pct: int,
        api_key: str,
        region: str,
        job_exists_fn=None,
    ) -> dict:
        with self._lock:
            if self.batch_state.get("running"):
                return {"ok": False, "error": "កំពុងបង្កើតសំឡេងរួចហើយ សូមរង់ចាំឲ្យចប់សិន!"}
            if not jobs:
                return {"ok": False, "code": "no_files", "error": "អត់មាន Files ទេ! មិនអាចបង្កើតសំឡេងបាន។"}
            self._batch_cancel.clear()
            self._deleted_job_ids.clear()
            self._job_exists_fn = job_exists_fn
            self.batch_state = {
                "running": True,
                "pct": 2,
                "msg": f"Preparing {len(jobs)} file(s)...",
                "ok": None,
                "code": "",
                "outputs": [],
                "skipped": 0,
            }

        def _worker() -> None:
            asyncio.run(
                self._run_batch_async(
                    jobs, engine, voice_label, gemini_style, speed_adj, pitch_adj, volume_pct, api_key, region
                )
            )

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True, "count": len(jobs)}

    async def _run_batch_async(
        self,
        jobs: List[dict],
        engine: str,
        voice_label: str,
        gemini_style: str,
        speed_adj: int,
        pitch_adj: int,
        volume_pct: int,
        api_key: str,
        region: str,
    ) -> None:
        try:
            if engine == "gemini":
                voice = GEMINI_VOICES.get(voice_label, "Leda")
                base_pitch, base_rate = 1.0, 0
            else:
                voice, base_pitch, base_rate = EDGE_VOICES.get(voice_label, ("km-KH-SreymomNeural", 1.0, 0))

            rate_str = f"{base_rate + speed_adj:+d}%"
            pitch_factor = max(0.65, min(1.45, base_pitch * (1.0 + pitch_adj / 100.0)))
            user_speed = max(0.5, min(1.5, 1.0 + speed_adj / 100.0)) if engine == "gemini" else 1.0
            style_prompt = GEMINI_STYLES.get(gemini_style, "") if engine == "gemini" else ""
            vol_factor = max(0.5, min(3.0, volume_pct / 100.0))
            sem = asyncio.Semaphore(1 if engine == "gemini" else 4)
            pace_state = {"delay": 0.4} if engine == "gemini" else None

            def _is_job_deleted(jid: str) -> bool:
                with self._lock:
                    if str(jid) in self._deleted_job_ids:
                        return True
                    fn = self._job_exists_fn
                if fn is not None:
                    try:
                        return not bool(fn(jid))
                    except Exception:
                        return False
                return False

            total_files = len(jobs)
            outputs: List[dict] = []
            total_skipped = 0
            deleted_count = 0
            empty_count = 0

            for f_idx, job in enumerate(jobs):
                if self._batch_cancel.is_set():
                    break
                job_id = job["id"]
                if _is_job_deleted(job_id):
                    deleted_count += 1
                    logger.info("Skipping deleted job %s during batch TTS", job_id)
                    continue
                stem = Path(job["filename"]).stem
                out_dir = self.outputs_dir / job_id
                out_dir.mkdir(parents=True, exist_ok=True)
                out_mp3 = out_dir / f"{stem}.mp3"

                segs_raw = job.get("segments") or []
                entries: List[Tuple[int, int, str]] = []
                video_dur_sec = float(job.get("duration_sec") or 0.0)
                raw_video_path = job.get("input_path") or job.get("source_path") or ""
                if video_dur_sec <= 0.0 and raw_video_path and os.path.exists(raw_video_path):
                    try:
                        from engine.exporter import VideoExporter
                        video_dur_sec = float(VideoExporter().probe_duration(Path(raw_video_path)) or 0.0)
                    except Exception:
                        video_dur_sec = 0.0
                video_dur_ms = int(round(video_dur_sec * 1000)) if video_dur_sec > 0.0 else 0
                max_end_ms = video_dur_ms
                for s in segs_raw:
                    txt = (s.get("translated_text") or s.get("text") or "").strip()
                    cleaned = clean_speakable_text(txt)
                    s_ms = int(round(max(0.0, float(s.get("start", 0.0))) * 1000))
                    e_ms = int(round(max(s_ms + 100, float(s.get("end", 0.0)) * 1000)))
                    if video_dur_ms > 0:
                        if s_ms >= video_dur_ms:
                            continue
                        if e_ms > video_dur_ms:
                            e_ms = video_dur_ms
                    elif e_ms > max_end_ms:
                        max_end_ms = e_ms
                    if cleaned and has_speakable_text(cleaned):
                        entries.append((s_ms, e_ms, cleaned))

                if not entries:
                    empty_count += 1
                    continue

                total = len(entries)
                fitted: List[Optional[Tuple[int, str, int, int]]] = [None] * total
                completed = 0

                with self._lock:
                    self.batch_state["msg"] = f"Generating voice ({f_idx + 1}/{total_files}): {stem}"
                    self.batch_state["pct"] = int(f_idx / total_files * 95) + 2

                try:
                    with tempfile.TemporaryDirectory() as tmpdir:
                        async def process_entry(i: int, start_ms: int, end_ms: int, text: str) -> None:
                            nonlocal completed
                            raw_path = os.path.join(tmpdir, f"raw_{i}.mp3")
                            fit_path = os.path.join(tmpdir, f"fit_{i}.mp3")
                            async with sem:
                                if self._batch_cancel.is_set() or _is_job_deleted(job_id):
                                    return
                                if pace_state and pace_state.get("delay", 0) > 0:
                                    await asyncio.sleep(pace_state["delay"])
                                ok = False
                                try:
                                    ok = await synth_tts(
                                        text,
                                        voice,
                                        rate_str,
                                        raw_path,
                                        engine=engine,
                                        api_key=api_key,
                                        region=region,
                                        style_prompt=style_prompt,
                                        pace_state=pace_state,
                                        allow_skip=True,
                                    )
                                except ValueError as ve:
                                    msg_s = str(ve)
                                    if "429" in msg_s or "PerDay" in msg_s or "API Key" in msg_s:
                                        raise
                                    logger.warning("TTS line %d failed on %s: %s", i, stem, msg_s)
                                    ok = False
                                except Exception as exc_line:
                                    logger.warning("TTS line %d error on %s: %s", i, stem, exc_line)
                                    ok = False
                                if ok:
                                    dur_ms = get_duration_ms(raw_path)
                                    next_start_ms = entries[i + 1][0] if i + 1 < total else max(end_ms, max_end_ms)
                                    slot_ms = max(250, end_ms - start_ms)
                                    max_allowed = max(250, next_start_ms - start_ms - 30)
                                    avail_ms = min(max_allowed, max(slot_ms, max_allowed))
                                    auto_fit = min(dur_ms / avail_ms, 1.35) if dur_ms > avail_ms else 1.0
                                    speed_factor = max(0.5, min(1.5, auto_fit * user_speed))
                                    if abs(speed_factor - 1.0) <= 0.01 and abs(pitch_factor - 1.0) <= 0.01:
                                        fitted[i] = (start_ms, raw_path, dur_ms, avail_ms)
                                    else:
                                        await asyncio.to_thread(apply_pitch_and_speed, raw_path, fit_path, speed_factor, pitch_factor)
                                        fit_dur = get_duration_ms(fit_path)
                                        fitted[i] = (start_ms, fit_path, fit_dur, avail_ms)
                            completed += 1
                            with self._lock:
                                self.batch_state["pct"] = int((f_idx + completed / total) / total_files * 95)
                                self.batch_state["msg"] = f"Generating voice ({f_idx + 1}/{total_files}): {completed}/{total} lines"

                        await asyncio.gather(*(process_entry(i, s, e, t) for i, (s, e, t) in enumerate(entries)))

                        # Multi-pass retry for ALL missed lines so no subtitle is left silent
                        for retry_round in range(3):
                            if self._batch_cancel.is_set() or _is_job_deleted(job_id):
                                break
                            missed = [i for i, item in enumerate(fitted) if item is None]
                            if not missed:
                                break
                            backoff = 0.8 * (retry_round + 1)
                            with self._lock:
                                self.batch_state["msg"] = f"Retrying {len(missed)} missed line(s) ({f_idx + 1}/{total_files}, pass {retry_round + 1}/3)..."
                            for i in missed:
                                if self._batch_cancel.is_set():
                                    break
                                start_ms, end_ms, text = entries[i]
                                raw_path = os.path.join(tmpdir, f"raw_{i}.mp3")
                                fit_path = os.path.join(tmpdir, f"fit_{i}.mp3")
                                await asyncio.sleep(backoff)
                                try:
                                    ok = await synth_tts(
                                        text,
                                        voice,
                                        rate_str,
                                        raw_path,
                                        engine=engine,
                                        api_key=api_key,
                                        region=region,
                                        style_prompt=style_prompt,
                                        pace_state=pace_state,
                                        allow_skip=(retry_round < 2),
                                    )
                                except Exception as exc_r:
                                    logger.warning("Retry %d line %d failed on %s: %s", retry_round + 1, i, stem, exc_r)
                                    ok = False
                                if ok:
                                    dur_ms = get_duration_ms(raw_path)
                                    next_start_ms = entries[i + 1][0] if i + 1 < total else max(end_ms, max_end_ms)
                                    slot_ms = max(250, end_ms - start_ms)
                                    max_allowed = max(250, next_start_ms - start_ms - 30)
                                    avail_ms = min(max_allowed, max(slot_ms, max_allowed))
                                    auto_fit = min(dur_ms / avail_ms, 1.35) if dur_ms > avail_ms else 1.0
                                    speed_factor = max(0.5, min(1.5, auto_fit * user_speed))
                                    if abs(speed_factor - 1.0) <= 0.01 and abs(pitch_factor - 1.0) <= 0.01:
                                        fitted[i] = (start_ms, raw_path, dur_ms, avail_ms)
                                    else:
                                        await asyncio.to_thread(apply_pitch_and_speed, raw_path, fit_path, speed_factor, pitch_factor)
                                        fit_dur = get_duration_ms(fit_path)
                                        fitted[i] = (start_ms, fit_path, fit_dur, avail_ms)

                        timeline_items: List[Tuple[int, str, Optional[int]]] = []
                        for item in fitted:
                            if item is None:
                                total_skipped += 1
                                continue
                            s_ms, p_file, _d, a_ms = item
                            timeline_items.append((s_ms, p_file, a_ms))

                        if _is_job_deleted(job_id):
                            deleted_count += 1
                            continue
                        if timeline_items:
                            await asyncio.to_thread(render_timeline_mp3, timeline_items, max_end_ms, str(out_mp3), vol_factor)
                            outputs.append({
                                "job_id": job_id,
                                "name": f"{stem}.mp3",
                                "url": f"/api/tts/download/{job_id}?t={uuid.uuid4().hex[:6]}",
                            })
                except ValueError:
                    raise
                except Exception as file_exc:
                    logger.warning("File %s failed during batch TTS, continuing others: %s", stem, file_exc)
                    total_skipped += len(entries)
                    continue

            if self._batch_cancel.is_set():
                with self._lock:
                    self.batch_state = {
                        "running": False,
                        "pct": self.batch_state.get("pct", 0),
                        "msg": f"Stopped by user ({len(outputs)} file(s) completed).",
                        "ok": False,
                        "outputs": outputs,
                        "skipped": total_skipped,
                    }
                return

            if not outputs:
                if deleted_count > 0 and (deleted_count + empty_count) >= total_files:
                    err_code = "no_files"
                    err_msg = "អត់មាន Files ទេ! បានបញ្ឈប់ការបង្កើតសំឡេងដោយស្វ័យប្រវត្តិ ព្រោះ Files ត្រូវបានលុប។"
                elif empty_count >= total_files:
                    err_code = "empty_text"
                    err_msg = "អត់មានអត្ថបទសម្រាប់បង្កើតសំឡេងទេ! មិនអាចបង្កើតសំឡេងបាន។"
                else:
                    err_code = "failed"
                    err_msg = "Could not generate audio. Check internet or API key."
                with self._lock:
                    self.batch_state = {
                        "running": False,
                        "pct": 0,
                        "msg": err_msg,
                        "ok": False,
                        "code": err_code,
                        "outputs": [],
                        "skipped": total_skipped,
                    }
                return

            extra_parts = []
            if total_skipped:
                extra_parts.append(f"{total_skipped} line(s) skipped")
            if deleted_count:
                extra_parts.append(f"{deleted_count} deleted file(s) skipped")
            extra = f" ({', '.join(extra_parts)})" if extra_parts else ""
            with self._lock:
                self.batch_state = {
                    "running": False,
                    "pct": 100,
                    "msg": f"Completed! Generated {len(outputs)}/{total_files} MP3 file(s){extra}.",
                    "ok": True,
                    "code": "ok",
                    "outputs": outputs,
                    "skipped": total_skipped,
                }
        except Exception as exc:
            logger.exception("TTS batch failed: %s", exc)
            with self._lock:
                self.batch_state = {
                    "running": False,
                    "pct": 0,
                    "msg": f"Error: {exc}",
                    "ok": False,
                    "outputs": [],
                    "skipped": 0,
                }

    def start_text_tts(
        self,
        text: str,
        engine: str,
        voice_label: str,
        gemini_style: str,
        speed_adj: int,
        pitch_adj: int,
        volume_pct: int,
        api_key: str,
        region: str,
    ) -> dict:
        text = (text or "").strip()
        if not text:
            return {"ok": False, "error": "សូមបញ្ចូលអត្ថបទខ្មែរជាមុនសិន!"}
        with self._lock:
            if self.text_state.get("running"):
                return {"ok": False, "error": "កំពុងបង្កើតសំឡេងរួចហើយ!"}
            self._text_cancel.clear()
            self.text_state = {
                "running": True,
                "pct": 5,
                "msg": "Generating audio...",
                "ok": None,
                "audio_url": "",
                "output_path": "",
            }

        threading.Thread(
            target=lambda: asyncio.run(
                self._run_text_async(text, engine, voice_label, gemini_style, speed_adj, pitch_adj, volume_pct, api_key, region)
            ),
            daemon=True,
        ).start()
        return {"ok": True}

    async def _run_text_async(
        self,
        text: str,
        engine: str,
        voice_label: str,
        gemini_style: str,
        speed_adj: int,
        pitch_adj: int,
        volume_pct: int,
        api_key: str,
        region: str,
    ) -> None:
        try:
            if engine == "gemini":
                voice = GEMINI_VOICES.get(voice_label, "Leda")
                base_pitch, base_rate = 1.0, 0
            else:
                voice, base_pitch, base_rate = EDGE_VOICES.get(voice_label, ("km-KH-SreymomNeural", 1.0, 0))

            rate_str = f"{base_rate + speed_adj:+d}%"
            pitch_factor = max(0.65, min(1.45, base_pitch * (1.0 + pitch_adj / 100.0)))
            user_speed = max(0.5, min(1.5, 1.0 + speed_adj / 100.0)) if engine == "gemini" else 1.0
            style_prompt = GEMINI_STYLES.get(gemini_style, "") if engine == "gemini" else ""
            vol_factor = max(0.5, min(3.0, volume_pct / 100.0))

            out_dir = self.outputs_dir / "_tts_text"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_mp3 = out_dir / "khmer_voice.mp3"

            if is_srt_content(text):
                entries, max_end_ms = parse_srt_text(text)
                if not entries:
                    raise ValueError("No readable text found in SRT.")
                fake_job = {
                    "id": "_tts_text",
                    "filename": "khmer_voice.srt",
                    "duration_sec": max_end_ms / 1000.0,
                    "segments": [{"start": s / 1000.0, "end": e / 1000.0, "text": t} for s, e, t in entries],
                }
                sem = asyncio.Semaphore(1 if engine == "gemini" else 4)
                pace_state = {"delay": 0.4} if engine == "gemini" else None
                fitted: List[Optional[Tuple[int, str, int, int]]] = [None] * len(entries)
                with tempfile.TemporaryDirectory() as tmpdir:
                    async def _pe(i: int, s_ms: int, e_ms: int, line_txt: str) -> None:
                        rp = os.path.join(tmpdir, f"r_{i}.mp3")
                        fp = os.path.join(tmpdir, f"f_{i}.mp3")
                        async with sem:
                            if self._text_cancel.is_set():
                                return
                            if pace_state and pace_state.get("delay", 0) > 0:
                                await asyncio.sleep(pace_state["delay"])
                            ok = await synth_tts(line_txt, voice, rate_str, rp, engine, api_key, region, style_prompt, pace_state=pace_state, allow_skip=True)
                            if ok:
                                dur_ms = get_duration_ms(rp)
                                nxt = entries[i + 1][0] if i + 1 < len(entries) else max(e_ms, s_ms + dur_ms)
                                avail = max(max(250, e_ms - s_ms), nxt - s_ms - 30)
                                af = min(dur_ms / avail, 1.65) if dur_ms > avail else 1.0
                                sf = max(0.5, min(1.8, af * user_speed))
                                if abs(sf - 1.0) <= 0.01 and abs(pitch_factor - 1.0) <= 0.01:
                                    fitted[i] = (s_ms, rp, dur_ms, avail)
                                else:
                                    await asyncio.to_thread(apply_pitch_and_speed, rp, fp, sf, pitch_factor)
                                    fitted[i] = (s_ms, fp, get_duration_ms(fp), avail)
                        with self._lock:
                            done_c = sum(1 for x in fitted if x is not None)
                            self.text_state["pct"] = min(92, int((i + 1) / len(entries) * 90))
                            self.text_state["msg"] = f"Generating {done_c}/{len(entries)} lines..."

                    await asyncio.gather(*(_pe(i, s, e, t) for i, (s, e, t) in enumerate(entries)))
                    tl = [(it[0], it[1], it[3]) for it in fitted if it is not None]
                    if not tl:
                        raise RuntimeError("Could not synthesize any SRT line.")
                    await asyncio.to_thread(render_timeline_mp3, tl, max_end_ms, str(out_mp3), vol_factor)
            else:
                chunks = split_text(text, max_chars=900 if engine == "gemini" else 2500)
                results: List[Optional[str]] = [None] * len(chunks)
                sem = asyncio.Semaphore(1 if engine == "gemini" else 10)
                pace_state = {"delay": 0.4} if engine == "gemini" else None
                with tempfile.TemporaryDirectory() as tmpdir:
                    async def _pc(i: int, ch: str) -> None:
                        rp = os.path.join(tmpdir, f"r_{i}.mp3")
                        pp = os.path.join(tmpdir, f"p_{i}.mp3")
                        async with sem:
                            if self._text_cancel.is_set():
                                return
                            if pace_state and pace_state.get("delay", 0) > 0:
                                await asyncio.sleep(pace_state["delay"])
                            ok = await synth_tts(ch, voice, rate_str, rp, engine, api_key, region, style_prompt, pace_state=pace_state)
                            if ok:
                                await asyncio.to_thread(apply_pitch_and_speed, rp, pp, user_speed, pitch_factor)
                                results[i] = pp
                        with self._lock:
                            self.text_state["pct"] = min(92, int((i + 1) / len(chunks) * 90))
                            self.text_state["msg"] = f"Generating part {i + 1}/{len(chunks)}..."

                    await asyncio.gather(*(_pc(i, c) for i, c in enumerate(chunks)))
                    parts = [p for p in results if p is not None]
                    if not parts:
                        raise RuntimeError("Could not generate speech audio.")
                    await asyncio.to_thread(concat_mp3_files, parts, str(out_mp3), vol_factor)

            with self._lock:
                self.text_state = {
                    "running": False,
                    "pct": 100,
                    "msg": "Completed! Ready to play or save MP3.",
                    "ok": True,
                    "audio_url": f"/api/tts/download-text?t={uuid.uuid4().hex[:6]}",
                    "output_path": str(out_mp3),
                }
        except Exception as exc:
            logger.exception("TTS text failed: %s", exc)
            with self._lock:
                self.text_state = {
                    "running": False,
                    "pct": 0,
                    "msg": f"Error: {exc}",
                    "ok": False,
                    "audio_url": "",
                    "output_path": "",
                }
