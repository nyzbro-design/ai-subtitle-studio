from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

import sys as _sys

APP_VERSION = "1.0.2"
APP_NAME = "AI Subtitle Studio"
# Set this to your public HTTPS version.json URL (e.g. GitHub Releases raw URL) before running Build_Installer_EXE.bat
UPDATE_MANIFEST_URL = "https://github.com/nyzbro-design/ai-subtitle-studio/releases/latest/download/version.json"

if getattr(_sys, "frozen", False):
    BASE_DIR = Path(_sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(_sys, "_MEIPASS", BASE_DIR))
else:
    BASE_DIR = Path(__file__).resolve().parent.parent
    BUNDLE_DIR = BASE_DIR


def _resolve_user_root() -> Path:
    if getattr(_sys, "frozen", False) and os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if local_app:
            return Path(local_app) / APP_NAME
    return BASE_DIR


USER_DATA_ROOT = _resolve_user_root()
DATA_DIR = USER_DATA_ROOT / "data"
UPLOADS_DIR = USER_DATA_ROOT / "uploads"
OUTPUTS_DIR = USER_DATA_ROOT / "outputs"
TEMP_DIR = USER_DATA_ROOT / "temp"
MODELS_DIR = USER_DATA_ROOT / "models"
SETTINGS_FILE = DATA_DIR / "settings.json"
DB_FILE = DATA_DIR / "studio.db"

for _d in (DATA_DIR, UPLOADS_DIR, OUTPUTS_DIR, TEMP_DIR, MODELS_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def _merge_api_keys_if_missing(src_file: Path, dst_file: Path) -> None:
    try:
        src_data = json.loads(src_file.read_text(encoding="utf-8"))
        if not isinstance(src_data, dict):
            return
        dst_data = json.loads(dst_file.read_text(encoding="utf-8")) if dst_file.exists() else {}
        if not isinstance(dst_data, dict):
            dst_data = {}
        changed = False
        key_fields = (
            "deepgram_api_key", "groq_api_keys",
            "tts_azure_key", "tts_azure_region", "tts_gemini_key",
            "gemini_api_key", "openai_api_key", "openrouter_api_key",
            "translate_api_key", "update_manifest_url",
        )
        for k in key_fields:
            sv = str(src_data.get(k) or "").strip()
            dv = str(dst_data.get(k) or "").strip()
            if sv and not dv:
                dst_data[k] = src_data[k]
                changed = True
        if not dst_file.exists():
            dst_file.write_text(json.dumps(src_data, indent=2, ensure_ascii=False), encoding="utf-8")
        elif changed:
            dst_file.write_text(json.dumps(dst_data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _migrate_legacy_data_once() -> None:
    if USER_DATA_ROOT == BASE_DIR:
        return
    try:
        import shutil
        candidates = [BASE_DIR / "data"]
        # Also check extracted project root when running from dist\AI Subtitle Studio\AI Subtitle Studio.exe
        if BASE_DIR.parent.name.lower() == "dist":
            candidates.append(BASE_DIR.parent.parent / "data")
        for old_data in candidates:
            if not old_data.exists():
                continue
            src_set = old_data / "settings.json"
            if src_set.exists():
                _merge_api_keys_if_missing(src_set, SETTINGS_FILE)
            src_db = old_data / "studio.db"
            if src_db.exists() and not DB_FILE.exists():
                shutil.copy2(src_db, DB_FILE)
            old_proj = old_data / "projects"
            new_proj = DATA_DIR / "projects"
            if old_proj.exists():
                new_proj.mkdir(parents=True, exist_ok=True)
                for pf in old_proj.glob("*.aisub"):
                    dst_pf = new_proj / pf.name
                    if not dst_pf.exists():
                        shutil.copy2(pf, dst_pf)
    except Exception:
        pass


_migrate_legacy_data_once()


ModelTier = Literal["small", "base", "tiny", "auto"]
ComputeMode = Literal["auto", "int8_float16", "float16", "int8"]


@dataclass
class SubtitleStyle:
    font_size: int = 36
    position: Literal["Bottom", "Top", "Center"] = "Bottom"
    text_color: str = "#FFFFFF"
    background: bool = True
    outline: bool = True
    font_name: str = "Noto Sans Khmer"


@dataclass
class EngineSettings:
    # Speech Recognition Engine: sensevoice (default) | deepgram_nova3 | deepgram_nova2 | whisper
    asr_engine: str = "sensevoice"
    deepgram_api_key: str = field(
        default_factory=lambda: os.environ.get("DEEPGRAM_API_KEY", "")
    )
    groq_api_keys: str = field(
        default_factory=lambda: os.environ.get("GROQ_API_KEY", "").strip()
    )
    auto_translate_after_caption: bool = True
    update_manifest_url: str = ""

    # Whisper (faster-whisper + CTranslate2)
    preferred_model: ModelTier = "base"
    compute_mode: ComputeMode = "auto"
    batch_size: int = 1
    beam_size: int = 1
    vad_filter: bool = True
    chunk_duration_sec: int = 300

    # WhisperX Alignment (only when supported & sufficient memory is free)
    enable_whisperx: bool = True

    # Multi-AI Translation Key Pool (newline or comma-separated for rotation & failover)
    translation_provider: str = "auto"  # auto | google_translate | gemini | openai | deepl
    google_translate_api_key: str = field(
        default_factory=lambda: os.environ.get("GOOGLE_TRANSLATE_API_KEY", "")
    )
    google_credentials_path: str = field(
        default_factory=lambda: os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")
    )
    gemini_api_keys: str = field(
        default_factory=lambda: os.environ.get("GEMINI_API_KEY", "")
    )
    openai_api_keys: str = field(
        default_factory=lambda: os.environ.get("OPENAI_API_KEY", "")
    )
    deepl_api_keys: str = field(
        default_factory=lambda: os.environ.get("DEEPL_API_KEY", "")
    )

    # Batch & Memory Protection
    max_concurrent_jobs: int = 1
    ram_soft_limit_pct: float = 82.0
    ram_hard_limit_pct: float = 90.0
    vram_soft_limit_pct: float = 85.0
    vram_hard_limit_pct: float = 92.0


    # Khmer AI Voice (TTS): edge (Free) | azure | gemini
    tts_engine: str = "edge"
    tts_voice: str = "ស្ត្រី — ស្រីមុំ (ធម្មតា)"
    tts_gemini_voice: str = "ស្ត្រី — Leda (យុវវ័យ/ស្រួយពីរោះ)"
    tts_gemini_style: str = "យុវវ័យ រស់រវើក/ពីរោះ (Youthful)"
    tts_speed: int = 0
    tts_pitch: int = 0
    tts_volume: int = 150
    tts_azure_key: str = field(
        default_factory=lambda: os.environ.get("AZURE_SPEECH_KEY", "")
    )
    tts_azure_region: str = field(
        default_factory=lambda: os.environ.get("AZURE_SPEECH_REGION", "southeastasia")
    )
    tts_gemini_key: str = field(
        default_factory=lambda: os.environ.get("GEMINI_TTS_API_KEY", "")
    )

    prefer_nvenc: bool = True
    subtitle_style: SubtitleStyle = field(default_factory=SubtitleStyle)

    def to_dict(self) -> dict:
        return asdict(self)

    def to_public_dict(self) -> dict:
        d = self.to_dict()
        has_any = any([
            d.get("google_translate_api_key"),
            d.get("google_credentials_path"),
            d.get("gemini_api_keys"),
            d.get("openai_api_keys"),
            d.get("deepl_api_keys"),
        ])
        d["has_api_key"] = bool(has_any)
        return d


def load_settings() -> EngineSettings:
    if SETTINGS_FILE.exists():
        try:
            raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            sub_raw = raw.pop("subtitle_style", {})
            sub = SubtitleStyle(**{
                k: v for k, v in sub_raw.items() if k in SubtitleStyle.__dataclass_fields__
            })
            valid = {
                k: v for k, v in raw.items() if k in EngineSettings.__dataclass_fields__
            }
            return EngineSettings(**valid, subtitle_style=sub)
        except Exception:
            pass
    return EngineSettings()


def save_settings(settings: EngineSettings) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(asdict(settings), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(str(tmp), str(SETTINGS_FILE))
