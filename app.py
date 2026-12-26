from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading

import io
import json
import shutil
import time
import uuid
import zipfile
from dataclasses import asdict
from pathlib import Path
from typing import List, Optional

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from urllib.parse import quote
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from engine.aligner import WhisperXAligner
from engine.asr import ASREngine
import logging
from logging.handlers import RotatingFileHandler
from engine.config import DATA_DIR as _LOG_DATA_DIR
_LOG_DATA_DIR.mkdir(parents=True, exist_ok=True)
_dev_handler = RotatingFileHandler(str(_LOG_DATA_DIR / "developer.log"), maxBytes=2_000_000, backupCount=2, encoding="utf-8")
_dev_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
_root_logger = logging.getLogger("ai_subtitle_studio")
_root_logger.setLevel(logging.INFO)
if not _root_logger.handlers:
    _root_logger.addHandler(_dev_handler)

from engine.config import (
    APP_VERSION,
    BASE_DIR,
    BUNDLE_DIR,
    DATA_DIR,
    UPDATE_MANIFEST_URL,
    DB_FILE,
    OUTPUTS_DIR,
    UPLOADS_DIR,
    EngineSettings,
    load_settings,
    save_settings,
)
from engine.exporter import VideoExporter
from engine.hardware import HardwareMonitor
from engine.queue_manager import BatchQueueManager
from engine.srt_utils import SubtitleSegment, segments_to_srt, write_srt_file
from engine.state_store import StateStore
from engine.translator import SUPPORTED_LANGUAGES, CloudTranslator
from engine.video_studio import VideoStudioManager, list_system_fonts
from engine.vocal_remover import VocalRemoverManager
from engine.tts_engine import (
    EDGE_VOICES,
    GEMINI_STYLES,
    GEMINI_VOICES,
    KhmerTTSManager,
    clean_speakable_text,
    has_speakable_text,
    verify_tts_keys,
)

STATIC_DIR = BUNDLE_DIR / "static"

settings: EngineSettings = load_settings()
hardware = HardwareMonitor()
store = StateStore(DB_FILE)
asr_engine = ASREngine(hardware=hardware, settings=settings)
aligner = WhisperXAligner(hardware=hardware, settings=settings)
translator = CloudTranslator(settings=settings)
exporter = VideoExporter(hardware=hardware)
tts_manager = KhmerTTSManager(outputs_dir=OUTPUTS_DIR)
video_manager = VideoStudioManager(outputs_dir=OUTPUTS_DIR)
vocal_manager = VocalRemoverManager(outputs_dir=OUTPUTS_DIR)
VIDEO_ASSETS_DIR = _LOG_DATA_DIR / 'video_assets'
VIDEO_ASSETS_DIR.mkdir(parents=True, exist_ok=True)
queue_manager = BatchQueueManager(
    store=store,
    hardware=hardware,
    settings=settings,
    asr=asr_engine,
    aligner=aligner,
    translator=translator,
    exporter=exporter,
)

app = FastAPI(title="AI Subtitle Studio", version="1.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class SettingsUpdate(BaseModel):
    preferred_model: Optional[str] = None
    compute_mode: Optional[str] = None
    batch_size: Optional[int] = None
    beam_size: Optional[int] = None
    vad_filter: Optional[bool] = None
    chunk_duration_sec: Optional[int] = None
    enable_whisperx: Optional[bool] = None
    google_translate_api_key: Optional[str] = None
    google_credentials_path: Optional[str] = None
    prefer_nvenc: Optional[bool] = None
    translation_provider: Optional[str] = None
    gemini_api_keys: Optional[str] = None
    asr_engine: Optional[str] = None
    deepgram_api_key: Optional[str] = None
    groq_api_keys: Optional[str] = None
    auto_translate_after_caption: Optional[bool] = None
    openai_api_keys: Optional[str] = None
    deepl_api_keys: Optional[str] = None
    tts_engine: Optional[str] = None
    tts_voice: Optional[str] = None
    tts_gemini_voice: Optional[str] = None
    tts_gemini_style: Optional[str] = None
    tts_speed: Optional[int] = None
    tts_pitch: Optional[int] = None
    tts_volume: Optional[int] = None
    tts_azure_key: Optional[str] = None
    tts_azure_region: Optional[str] = None
    tts_gemini_key: Optional[str] = None


class ActionRequest(BaseModel):
    source_lang: Optional[str] = None
    target_lang: Optional[str] = None


class MoveRequest(BaseModel):
    direction: str  # "up" | "down"


class SegmentsUpdate(BaseModel):
    segments: List[dict]


@app.get("/")
def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/languages")
def get_languages():
    return {"languages": SUPPORTED_LANGUAGES}


@app.get("/api/hardware")
def get_hardware():
    return hardware.get_snapshot().to_dict()


@app.get("/api/settings")
def get_settings():
    return settings.to_public_dict()


@app.put("/api/settings")
@app.post("/api/settings")
def update_settings(payload: SettingsUpdate):
    data = payload.model_dump(exclude_none=True)
    for k, v in data.items():
        if hasattr(settings, k):
            if k == "google_translate_api_key" and isinstance(v, str) and "..." in v:
                continue
            setattr(settings, k, v)
    save_settings(settings)
    return settings.to_public_dict()


@app.post("/api/jobs/upload")
async def upload_and_enqueue(
    files: List[UploadFile] = File(...),
    source_lang: str = Form("auto"),
    target_lang: str = Form("km"),
):
    """Stream uploaded media (.mov, .mp4, .mp3, .wav, .m4a) directly to disk."""
    created = []
    for uf in files:
        safe_name = Path(uf.filename or f"media_{uuid.uuid4().hex[:6]}.mp4").name
        dest = UPLOADS_DIR / f"{uuid.uuid4().hex[:8]}_{safe_name}"
        with dest.open("wb") as out_f:
            while True:
                chunk = await uf.read(1024 * 1024)
                if not chunk:
                    break
                out_f.write(chunk)
        await uf.close()
        job = queue_manager.enqueue_file(
            filename=safe_name,
            input_path=dest,
            source_lang=source_lang,
            target_lang=target_lang,
        )
        created.append(job)
    return {"jobs": created}




class EnqueuePathsRequest(BaseModel):
    paths: List[str]
    source_lang: str = "auto"
    target_lang: str = "km"


@app.post("/api/jobs/enqueue-paths")
def enqueue_local_paths(req: EnqueuePathsRequest):
    """Instant zero-copy enqueue for local desktop file paths."""
    import re
    def _nat_key(p: str):
        name = Path(p).name.lower()
        return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name)]

    valid = [Path(p) for p in sorted(req.paths, key=_nat_key) if Path(p).is_file()]
    created = []
    for p in valid:
        job = queue_manager.enqueue_file(
            filename=p.name,
            input_path=p,
            source_lang=req.source_lang,
            target_lang=req.target_lang,
        )
        created.append(job)
    return {"jobs": created}


@app.post("/api/queue/auto-caption")
def trigger_auto_caption(req: ActionRequest):
    count = queue_manager.start_auto_caption(source_lang=req.source_lang)
    return {"ok": True, "queued_count": count}


@app.post("/api/queue/auto-translation")
def trigger_auto_translation(req: ActionRequest):
    count = queue_manager.start_auto_translation(target_lang=req.target_lang)
    return {"ok": True, "queued_count": count}


@app.post("/api/queue/pause-all")
def pause_all_queue():
    queue_manager.pause_all()
    return {"ok": True, "paused": True}


@app.post("/api/queue/resume-all")
def resume_all_queue():
    queue_manager.resume_all()
    return {"ok": True, "paused": False}


class ReorderRequest(BaseModel):
    ordered_ids: List[str]


@app.post("/api/queue/reorder")
def reorder_queue(req: ReorderRequest):
    store.reorder_jobs(req.ordered_ids)
    return {"ok": True}


@app.post("/api/queue/sort-natural")
def sort_queue_natural():
    _push_undo_snapshot()
    store.sort_jobs_natural()
    return {"ok": True}


@app.post("/api/jobs/{job_id}/move")
def move_job(job_id: str, req: MoveRequest):
    store.move_job(job_id, req.direction)
    return {"ok": True}


@app.put("/api/jobs/{job_id}/segments")
def update_job_segments(job_id: str, req: SegmentsUpdate):
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    segs = [SubtitleSegment(**s) for s in req.segments]
    stem = Path(job["filename"]).stem
    job_out_dir = OUTPUTS_DIR / job_id
    job_out_dir.mkdir(parents=True, exist_ok=True)

    has_trans = any(s.translated_text for s in segs)
    srt_file = job_out_dir / f"{stem}.srt"
    write_srt_file(segs, srt_file, use_translated=has_trans, total_duration=float(job.get("duration_sec") or 0.0))

    store.update_job(
        job_id,
        srt_path=str(srt_file),
        segments_json=json.dumps([asdict(s) for s in segs], ensure_ascii=False),
    )
    return {"ok": True}


@app.get("/api/jobs")
def list_jobs():
    jobs = store.list_jobs()
    overall_pct = round(sum(float(j.get("progress") or 0.0) for j in jobs) / len(jobs), 1) if jobs else 0.0
    summary = {
        "total": len(jobs),
        "completed": sum(1 for j in jobs if j["status"] in ("captioned", "completed")),
        "processing": sum(1 for j in jobs if j["status"] == "processing"),
        "waiting": sum(1 for j in jobs if j["status"] in ("queued", "waiting_caption", "waiting_translate")),
        "overall_progress": overall_pct,
        "paused": queue_manager.is_paused(),
    }
    return {"jobs": jobs, "summary": summary}


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    queue_manager.cancel_job(job_id)
    return {"ok": True}


@app.post("/api/jobs/{job_id}/pause")
def pause_job(job_id: str):
    queue_manager.pause_job(job_id)
    return {"ok": True}


@app.post("/api/jobs/{job_id}/resume")
def resume_job(job_id: str):
    queue_manager.resume_job(job_id)
    return {"ok": True}



# --- Undo / Redo Snapshot Stack & Project (.aisub) Persistence ---
PROJECTS_DIR = _LOG_DATA_DIR / "projects"
PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
_UNDO_STACK: List[List[dict]] = []
_REDO_STACK: List[List[dict]] = []
_UNDO_MAX = 30
_UNDO_LOCK = threading.Lock() if "threading" in globals() else None


def _push_undo_snapshot() -> None:
    try:
        snap = store.export_all_rows()
        _UNDO_STACK.append(snap)
        if len(_UNDO_STACK) > _UNDO_MAX:
            del _UNDO_STACK[0]
        _REDO_STACK.clear()
    except Exception as _ue:
        logger.warning("Undo snapshot error: %s", _ue)


def _safe_project_name(raw: str) -> str:
    import re as _re
    s = _re.sub(r'[\\/:*?"<>|]+', '_', (raw or '').strip()).strip(' ._')
    return s[:80] if s else 'Project'


@app.get("/api/undo/status")
def undo_status():
    return {
        "can_undo": len(_UNDO_STACK) > 0,
        "can_redo": len(_REDO_STACK) > 0,
        "undo_count": len(_UNDO_STACK),
        "redo_count": len(_REDO_STACK),
    }


@app.post("/api/undo")
def api_undo():
    if not _UNDO_STACK:
        return {"ok": False, "error": "Nothing to undo", "can_undo": False, "can_redo": len(_REDO_STACK) > 0}
    cur = store.export_all_rows()
    prev = _UNDO_STACK.pop()
    _REDO_STACK.append(cur)
    store.replace_all_rows(prev)
    return {"ok": True, "count": len(prev), "can_undo": len(_UNDO_STACK) > 0, "can_redo": len(_REDO_STACK) > 0}


@app.post("/api/redo")
def api_redo():
    if not _REDO_STACK:
        return {"ok": False, "error": "Nothing to redo", "can_undo": len(_UNDO_STACK) > 0, "can_redo": False}
    cur = store.export_all_rows()
    nxt = _REDO_STACK.pop()
    _UNDO_STACK.append(cur)
    store.replace_all_rows(nxt)
    return {"ok": True, "count": len(nxt), "can_undo": len(_UNDO_STACK) > 0, "can_redo": len(_REDO_STACK) > 0}


def _fmt_proj_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.2f} MB"


@app.get("/api/projects")
def api_list_projects():
    items = []
    for p in sorted(PROJECTS_DIR.glob("*.aisub"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            st = p.stat()
            meta = {
                "name": p.stem,
                "filename": p.name,
                "size_bytes": st.st_size,
                "size_label": _fmt_proj_size(st.st_size),
                "updated_at": st.st_mtime,
                "is_autosave": p.stem == "_autosave",
                "job_count": 0,
                "aspect_ratio": "9:16",
                "first_file": "",
            }
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                jobs_list = d.get("jobs") or []
                meta["job_count"] = len(jobs_list)
                if d.get("name"):
                    meta["display_name"] = str(d["name"])
                studio = d.get("studio") or {}
                if studio.get("aspectRatio"):
                    meta["aspect_ratio"] = str(studio["aspectRatio"])
                if jobs_list and isinstance(jobs_list[0], dict):
                    meta["first_file"] = str(jobs_list[0].get("filename") or "")
            except Exception:
                pass
            items.append(meta)
        except Exception:
            continue
    return {"ok": True, "projects": items}


@app.post("/api/projects/create")
def api_create_project(payload: dict = Body(default={})):
    raw_name = str(payload.get("name") or "").strip()
    if not raw_name:
        existing = [p.stem for p in PROJECTS_DIR.glob("*.aisub") if p.stem != "_autosave"]
        idx = 1
        while f"Project_{idx}" in existing:
            idx += 1
        raw_name = f"Project_{idx}"
    safe = _safe_project_name(raw_name)
    _push_undo_snapshot()
    store.replace_all_rows([])
    data = {
        "version": 1,
        "name": raw_name,
        "saved_at": time.time(),
        "jobs": [],
        "studio": payload.get("studio") if isinstance(payload.get("studio"), dict) else {},
    }
    target = PROJECTS_DIR / f"{safe}.aisub"
    target.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return {
        "ok": True,
        "name": safe,
        "display_name": raw_name,
        "filename": target.name,
        "job_count": 0,
        "size_label": _fmt_proj_size(target.stat().st_size),
        "saved_at": data["saved_at"],
    }


@app.post("/api/projects/save")
def api_save_project(payload: dict = Body(default={})):
    raw_name = str(payload.get("name") or "").strip()
    if not raw_name:
        raw_name = time.strftime("Project_%Y%m%d_%H%M%S")
    safe = _safe_project_name(raw_name)
    data = {
        "version": 1,
        "name": raw_name,
        "saved_at": time.time(),
        "jobs": store.export_all_rows(),
        "studio": payload.get("studio") if isinstance(payload.get("studio"), dict) else {},
    }
    target = PROJECTS_DIR / f"{safe}.aisub"
    target.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": True, "name": safe, "filename": target.name, "job_count": len(data["jobs"]), "saved_at": data["saved_at"]}


@app.post("/api/projects/autosave")
def api_autosave_project(payload: dict = Body(default={})):
    jobs_rows = store.export_all_rows()
    active_raw = str(payload.get("name") or "").strip()
    data = {
        "version": 1,
        "name": active_raw or "Auto-Save",
        "saved_at": time.time(),
        "jobs": jobs_rows,
        "studio": payload.get("studio") if isinstance(payload.get("studio"), dict) else {},
    }
    encoded = json.dumps(data, ensure_ascii=False)
    (PROJECTS_DIR / "_autosave.aisub").write_text(encoded, encoding="utf-8")
    if active_raw and active_raw != "_autosave":
        safe = _safe_project_name(active_raw)
        if safe:
            (PROJECTS_DIR / f"{safe}.aisub").write_text(encoded, encoding="utf-8")
    return {"ok": True, "name": active_raw, "job_count": len(jobs_rows), "saved_at": data["saved_at"]}


@app.post("/api/projects/load")
def api_load_project(payload: dict = Body(default={})):
    safe = _safe_project_name(str(payload.get("name") or ""))
    target = PROJECTS_DIR / f"{safe}.aisub"
    if not target.exists():
        return {"ok": False, "error": "Project file not found"}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        rows = data.get("jobs") or []
        _push_undo_snapshot()
        store.replace_all_rows(rows)
        return {"ok": True, "name": data.get("name") or safe, "job_count": len(rows), "studio": data.get("studio") or {}}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.delete("/api/projects/{name}")
def api_delete_project(name: str):
    safe = _safe_project_name(name)
    target = PROJECTS_DIR / f"{safe}.aisub"
    if target.exists():
        target.unlink()
    thumb = PROJECTS_DIR / "_thumbs" / f"{safe}.jpg"
    if thumb.exists():
        try:
            thumb.unlink()
        except Exception:
            pass
    return {"ok": True}


@app.get("/api/projects/download/{name}")
def api_download_project(name: str):
    safe = _safe_project_name(name)
    target = PROJECTS_DIR / f"{safe}.aisub"
    if not target.exists():
        raise HTTPException(status_code=404, detail="Project not found")
    return FileResponse(str(target), media_type="application/json", filename=f"{safe}.aisub")


@app.post("/api/projects/import")
async def api_import_project(file: UploadFile = File(...)):
    try:
        raw = await file.read()
        data = json.loads(raw.decode("utf-8"))
        rows = data.get("jobs") or []
        name = _safe_project_name(str(data.get("name") or Path(file.filename or "Imported").stem))
        _push_undo_snapshot()
        store.replace_all_rows(rows)
        (PROJECTS_DIR / f"{name}.aisub").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        return {"ok": True, "name": name, "job_count": len(rows), "studio": data.get("studio") or {}}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    _push_undo_snapshot()
    queue_manager.cancel_job(job_id)
    tts_manager.cancel_job_ids([job_id])
    store.delete_job(job_id)
    return {"ok": True}


class BatchDeleteRequest(BaseModel):
    job_ids: List[str]


@app.post("/api/jobs/batch-pause")
def batch_pause_jobs(req: BatchDeleteRequest):
    for jid in req.job_ids:
        queue_manager.pause_job(jid)
    return {"ok": True}


@app.post("/api/jobs/batch-resume")
def batch_resume_jobs(req: BatchDeleteRequest):
    for jid in req.job_ids:
        queue_manager.resume_job(jid)
    return {"ok": True}


@app.post("/api/jobs/batch-delete")
def batch_delete_jobs(req: BatchDeleteRequest):
    _push_undo_snapshot()
    deleted = 0
    tts_manager.cancel_job_ids(req.job_ids)
    for jid in req.job_ids:
        queue_manager.cancel_job(jid)
        store.delete_job(jid)
        deleted += 1
    return {"ok": True, "deleted": deleted}


def _content_disposition_attachment(filename: str) -> str:
    ascii_name = filename.encode("ascii", "ignore").decode("ascii").strip() or "subtitle.srt"
    utf8_name = quote(filename)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}"


@app.get("/api/jobs/{job_id}/download/srt")
def download_srt(job_id: str):
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    stem = Path(job["filename"]).stem
    filename = f"{stem}.srt"
    segs_raw = job.get("segments") or []
    if segs_raw:
        segs = [SubtitleSegment(**s) for s in segs_raw]
        content = segments_to_srt(segs, use_translated=True, total_duration=float(job.get("duration_sec") or 0.0))
        return Response(
            content=content.encode("utf-8"),
            media_type="application/x-subrip; charset=utf-8",
            headers={"Content-Disposition": _content_disposition_attachment(filename)},
        )
    if not job.get("srt_path"):
        raise HTTPException(status_code=404, detail="SRT not ready")
    p = Path(job["srt_path"])
    if not p.exists():
        raise HTTPException(status_code=404, detail="SRT file missing")
    return FileResponse(str(p), media_type="application/x-subrip", filename=filename)


@app.get("/api/download-merged-srt")
def download_merged_srt(translated_only: bool = False):
    all_jobs = store.list_jobs()
    ready_jobs = [
        j for j in all_jobs
        if (j.get("segments") and len(j["segments"]) > 0)
    ]
    if not ready_jobs:
        raise HTTPException(status_code=400, detail="No subtitle segments ready to merge")

    if translated_only:
        filtered = [
            j for j in ready_jobs
            if j.get("status") == "completed"
            or any((s.get("translated_text") or "").strip() for s in (j.get("segments") or []))
        ]
        if filtered:
            ready_jobs = filtered

    merged_segs = []
    offset = 0.0
    for j in ready_jobs:
        segs_raw = j.get("segments") or []
        job_dur = float(j.get("duration_sec") or 0.0)
        max_end = 0.0
        for s in segs_raw:
            st = float(s.get("start", 0.0))
            en = float(s.get("end", 0.0))
            if en > max_end:
                max_end = en
            merged_segs.append(
                SubtitleSegment(
                    index=len(merged_segs) + 1,
                    start=offset + st,
                    end=offset + max(st + 0.05, en),
                    original_text=s.get("original_text", ""),
                    translated_text=s.get("translated_text", ""),
                )
            )
        step = max(job_dur, max_end)
        # Preserve trailing silent gap for this video before starting next video
        if job_dur - max_end > 0.40:
            merged_segs.append(
                SubtitleSegment(
                    index=len(merged_segs) + 1,
                    start=offset + max_end,
                    end=offset + job_dur,
                    original_text="\u200b",
                    translated_text="\u200b",
                )
            )
        offset += step

    content = segments_to_srt(merged_segs, use_translated=True, total_duration=offset)
    return Response(
        content=content.encode("utf-8"),
        media_type="application/x-subrip; charset=utf-8",
        headers={"Content-Disposition": _content_disposition_attachment("AI_Subtitle_Studio_Merged.srt")},
    )


@app.get("/api/download-all")
def download_all_zip(translated_only: bool = False):
    all_jobs = store.list_jobs()
    ready_jobs = [
        j for j in all_jobs
        if (j.get("segments") and len(j["segments"]) > 0) or (j.get("srt_path") and Path(j["srt_path"]).exists())
    ]
    if not ready_jobs:
        raise HTTPException(status_code=400, detail="No SRT files ready to save")

    if translated_only:
        filtered = [
            j for j in ready_jobs
            if j.get("status") == "completed"
            or any((s.get("translated_text") or "").strip() for s in (j.get("segments") or []))
        ]
        if filtered:
            ready_jobs = filtered

    buf = io.BytesIO()
    used_names = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for idx, j in enumerate(ready_jobs, start=1):
            stem = Path(j["filename"]).stem
            arcname = f"{stem}.srt"
            if arcname in used_names:
                arcname = f"{stem}_{idx}.srt"
            used_names.add(arcname)

            segs_raw = j.get("segments") or []
            if segs_raw:
                segs = [SubtitleSegment(**s) for s in segs_raw]
                content = segments_to_srt(segs, use_translated=True, total_duration=float(j.get("duration_sec") or 0.0))
                zf.writestr(arcname, content.encode("utf-8"))
            else:
                p = Path(j["srt_path"])
                zf.write(p, arcname=arcname)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="AI_Subtitle_Studio_SRTs.zip"'},
    )


# --- Khmer AI Voice (TTS) Endpoints (Edge TTS Free, Azure AI Speech, Gemini TTS) ---
class TTSVerifyKeysRequest(BaseModel):
    azure_key: str = ""
    azure_region: str = "southeastasia"
    gemini_key: str = ""


class TTSStartAllRequest(BaseModel):
    engine: Optional[str] = None
    voice: Optional[str] = None
    gemini_style: Optional[str] = None
    speed: int = 0
    pitch: int = 0
    volume: int = 150
    job_ids: Optional[List[str]] = None


class TTSTextRequest(BaseModel):
    text: str
    engine: Optional[str] = None
    voice: Optional[str] = None
    gemini_style: Optional[str] = None
    speed: int = 0
    pitch: int = 0
    volume: int = 150


def _resolve_tts_credentials(engine_key: str) -> tuple[str, str, str]:
    eng = (engine_key or settings.tts_engine or "edge").strip().lower()
    if eng == "azure":
        key = (settings.tts_azure_key or "").strip()
        region = (settings.tts_azure_region or "southeastasia").strip() or "southeastasia"
        return eng, key, region
    if eng == "gemini":
        key = (settings.tts_gemini_key or "").strip()
        if not key and (settings.gemini_api_keys or "").strip():
            # Fallback to first key in existing Gemini rotation pool
            for line in settings.gemini_api_keys.replace(",", "\n").splitlines():
                if line.strip():
                    key = line.strip()
                    break
        return eng, key, ""
    return "edge", "", ""


@app.get("/api/tts/options")
def tts_options():
    _, az_k, az_r = _resolve_tts_credentials("azure")
    _, gm_k, _ = _resolve_tts_credentials("gemini")
    return {
        "edge_voices": list(EDGE_VOICES.keys()),
        "gemini_voices": list(GEMINI_VOICES.keys()),
        "gemini_styles": list(GEMINI_STYLES.keys()),
        "engine": settings.tts_engine or "edge",
        "voice": settings.tts_voice,
        "gemini_voice": settings.tts_gemini_voice,
        "gemini_style": settings.tts_gemini_style,
        "speed": settings.tts_speed,
        "pitch": settings.tts_pitch,
        "volume": settings.tts_volume,
        "has_azure": bool(az_k),
        "has_gemini": bool(gm_k),
        "azure_region": az_r,
    }


@app.post("/api/tts/verify-keys")
def tts_verify_and_save_keys(req: TTSVerifyKeysRequest):
    res = verify_tts_keys(req.azure_key, req.azure_region, req.gemini_key)
    if not res.get("ok"):
        return res
    settings.tts_azure_key = req.azure_key.strip()
    settings.tts_azure_region = (req.azure_region or "southeastasia").strip() or "southeastasia"
    settings.tts_gemini_key = req.gemini_key.strip()
    save_settings(settings)
    return res


@app.post("/api/tts/start-all")
def tts_start_all(req: TTSStartAllRequest):
    eng, api_key, region = _resolve_tts_credentials(req.engine or settings.tts_engine)
    if eng == "azure" and not api_key:
        return {"ok": False, "error": "សូមបញ្ចូល Azure Speech API Key ជាមុនសិន!", "need_key": "azure"}
    if eng == "gemini" and not api_key:
        return {"ok": False, "error": "សូមបញ្ចូល Gemini API Key ជាមុនសិន!", "need_key": "gemini"}

    all_jobs = store.list_jobs()
    if not all_jobs:
        return {
            "ok": False,
            "code": "no_files",
            "error": "អត់មាន Files ទេ! មិនអាចបង្កើតសំឡេងបាន។ សូមបញ្ចូល Files ឬចុច Ctrl+Z ដើម្បីទាញយកវិញ។",
        }
    if req.job_ids:
        id_set = set(req.job_ids)
        target_jobs = [j for j in all_jobs if j["id"] in id_set and j.get("segments")]
    else:
        target_jobs = [j for j in all_jobs if j.get("segments")]

    if not target_jobs:
        return {
            "ok": False,
            "code": "no_subtitles",
            "error": "អត់មាន Files ឬ Subtitle រួចរាល់ទេ! មិនអាចបង្កើតសំឡេងបាន។ សូមចុច Auto Caption / Translation ជាមុនសិន។",
        }

    speakable_jobs = []
    for j in target_jobs:
        has_any_text = any(
            has_speakable_text(clean_speakable_text((s.get("translated_text") or s.get("text") or "").strip()))
            for s in (j.get("segments") or [])
        )
        if has_any_text:
            speakable_jobs.append(j)
    if not speakable_jobs:
        return {
            "ok": False,
            "code": "empty_text",
            "error": "អត់មានអត្ថបទសម្រាប់បង្កើតសំឡេងទេ! មិនអាចបង្កើតសំឡេងបាន។",
        }
    target_jobs = speakable_jobs

    voice_label = req.voice or (settings.tts_gemini_voice if eng == "gemini" else settings.tts_voice)
    style_label = req.gemini_style or settings.tts_gemini_style

    settings.tts_engine = eng
    if eng == "gemini":
        settings.tts_gemini_voice = voice_label
        settings.tts_gemini_style = style_label
    else:
        settings.tts_voice = voice_label
    settings.tts_speed = int(req.speed)
    settings.tts_pitch = int(req.pitch)
    settings.tts_volume = int(req.volume)
    save_settings(settings)

    return tts_manager.start_batch_jobs(
        jobs=target_jobs,
        engine=eng,
        voice_label=voice_label,
        gemini_style=style_label,
        speed_adj=int(req.speed),
        pitch_adj=int(req.pitch),
        volume_pct=int(req.volume),
        api_key=api_key,
        region=region,
        job_exists_fn=lambda jid: store.get_job(jid) is not None,
    )


@app.post("/api/tts/text")
def tts_start_text(req: TTSTextRequest):
    eng, api_key, region = _resolve_tts_credentials(req.engine or settings.tts_engine)
    if eng == "azure" and not api_key:
        return {"ok": False, "error": "សូមបញ្ចូល Azure Speech API Key ជាមុនសិន!", "need_key": "azure"}
    if eng == "gemini" and not api_key:
        return {"ok": False, "error": "សូមបញ្ចូល Gemini API Key ជាមុនសិន!", "need_key": "gemini"}
    voice_label = req.voice or (settings.tts_gemini_voice if eng == "gemini" else settings.tts_voice)
    style_label = req.gemini_style or settings.tts_gemini_style
    return tts_manager.start_text_tts(
        text=req.text,
        engine=eng,
        voice_label=voice_label,
        gemini_style=style_label,
        speed_adj=int(req.speed),
        pitch_adj=int(req.pitch),
        volume_pct=int(req.volume),
        api_key=api_key,
        region=region,
    )


class TTSCancelRequest(BaseModel):
    target: str = "all"


@app.post("/api/tts/cancel")
def tts_cancel(req: TTSCancelRequest):
    if req.target == "batch":
        return tts_manager.cancel_batch()
    if req.target == "text":
        return tts_manager.cancel_text()
    tts_manager.cancel_batch()
    tts_manager.cancel_text()
    return {"ok": True}


@app.get("/api/tts/status")
def tts_status():
    return tts_manager.get_status()


@app.get("/api/tts/download/{job_id}")
def tts_download_job(job_id: str):
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    stem = Path(job["filename"]).stem
    mp3_path = OUTPUTS_DIR / job_id / f"{stem}.mp3"
    if not mp3_path.exists():
        raise HTTPException(status_code=404, detail="MP3 not ready")
    return FileResponse(
        str(mp3_path),
        media_type="audio/mpeg",
        headers={"Content-Disposition": _content_disposition_attachment(f"{stem}.mp3")},
    )


@app.get("/api/tts/download-text")
def tts_download_text():
    mp3_path = OUTPUTS_DIR / "_tts_text" / "khmer_voice.mp3"
    if not mp3_path.exists():
        raise HTTPException(status_code=404, detail="MP3 not ready")
    return FileResponse(
        str(mp3_path),
        media_type="audio/mpeg",
        headers={"Content-Disposition": _content_disposition_attachment("khmer_voice.mp3")},
    )


@app.get("/api/tts/download-all")
def tts_download_all_zip():
    all_jobs = store.list_jobs()
    mp3_files = []
    for j in all_jobs:
        stem = Path(j["filename"]).stem
        p = OUTPUTS_DIR / j["id"] / f"{stem}.mp3"
        if p.exists():
            mp3_files.append((stem, p))
    if not mp3_files:
        raise HTTPException(status_code=400, detail="No MP3 files generated yet")
    buf = io.BytesIO()
    used_names = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for idx, (stem, p) in enumerate(mp3_files, start=1):
            arcname = f"{stem}.mp3"
            if arcname in used_names:
                arcname = f"{stem}_{idx}.mp3"
            used_names.add(arcname)
            zf.write(p, arcname=arcname)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="AI_Khmer_Voices_MP3.zip"'},
    )


# ---------------------------------------------------------------------------
# Video Studio (Batch 9:16/16:9, Text, Watermark, System Font, Image, 480p-4K)
# ---------------------------------------------------------------------------

class VideoExportRequest(BaseModel):
    job_ids: Optional[List[str]] = None
    aspect_ratio: str = "9:16"
    resolution: str = "1080p"
    fps: int = 30
    text: str = ""
    text_x: float = 0.5
    text_y: float = 0.82
    text_size: int = 42
    text_color: str = "#ffffff"
    text_opacity: float = 1.0
    watermark: str = ""
    wm_text2: str = ""
    wm_x: float = 0.5
    wm_y: float = 0.10
    wm_size: int = 28
    wm_color: str = "#000000"
    wm_stroke_color: str = "#ffffff"
    wm_color2: str = "#dc2626"
    wm_stroke_color2: str = "#ffffff"
    wm_stroke_w: int = 3
    wm_opacity: float = 1.0
    remove_voice: bool = False
    font_path: str = ""
    image_path: str = ""
    image_x: float = 0.82
    image_y: float = 0.15
    image_scale: float = 0.20
    image_opacity: float = 0.90
    burn_subtitles: bool = False
    subtitle_source: str = "translated"
    subtitle_size: int = 24
    subtitle_color: str = "#ffffff"
    subtitle_y: float = 0.88
    audio_mode: str = "original"
    original_mix_vol: float = 0.18
    video_vol: float = 1.0
    ai_audio_vol: float = 1.0
    fit_mode: str = "fit"
    video_zoom: float = 1.0
    flip_h: bool = False
    video_speed: float = 1.0
    brightness: float = 0.0
    contrast: float = 1.0
    saturation: float = 1.0
    blur_enabled: bool = False
    blur_x: float = 0.5
    blur_y: float = 0.86
    blur_w: float = 0.85
    blur_h: float = 0.12
    blur_strength: int = 18
    merge_all: bool = True
    out_format: str = "mp4"
    codec: str = "h264"
    bitrate_mbps: float = 0.0


@app.get("/api/video/fonts")
def video_list_fonts():
    return {"fonts": list_system_fonts()}


@app.get("/api/video/preview/{job_id}")
def video_preview_file(job_id: str):
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    p = job.get("input_path") or ""
    if not p or not Path(p).exists():
        raise HTTPException(status_code=404, detail="Video file not found")
    ext = Path(p).suffix.lower()
    mime_map = {
        ".mp4": "video/mp4",
        ".m4v": "video/mp4",
        ".mov": "video/quicktime",
        ".webm": "video/webm",
        ".mkv": "video/x-matroska",
        ".avi": "video/x-msvideo",
    }
    return FileResponse(str(p), media_type=mime_map.get(ext, "video/mp4"))


@app.post("/api/video/upload-image")
async def video_upload_image(file: UploadFile = File(...)):
    ext = Path(file.filename or "overlay.png").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        raise HTTPException(status_code=400, detail="Unsupported image type")
    VIDEO_ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    fname = f"img_{uuid.uuid4().hex[:10]}{ext}"
    dest = VIDEO_ASSETS_DIR / fname
    content = await file.read()
    dest.write_bytes(content)
    return {
        "ok": True,
        "path": str(dest),
        "name": file.filename or fname,
        "url": f"/api/video/asset/{fname}",
    }


@app.get("/api/video/asset/{filename}")
def video_get_asset(filename: str):
    safe_name = Path(filename).name
    p = VIDEO_ASSETS_DIR / safe_name
    if not p.exists():
        raise HTTPException(status_code=404, detail="Asset not found")
    return FileResponse(str(p))



@app.post("/api/video/pick-folder")
async def api_video_pick_folder(payload: dict = Body(default={})):
    """Open native Windows folder picker dialog and return selected path."""
    initial = str(payload.get("initial") or "").strip()
    def _pick() -> str:
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            try:
                root.attributes("-topmost", True)
            except Exception:
                pass
            init_dir = initial if (initial and os.path.isdir(initial)) else str(Path.home() / "Videos")
            if not os.path.isdir(init_dir):
                init_dir = str(Path.home())
            chosen = filedialog.askdirectory(initialdir=init_dir, title="Select Export Folder (ជ្រើសទីតាំងរក្សាទុកវីដេអូ)")
            try:
                root.destroy()
            except Exception:
                pass
            return chosen or ""
        except Exception as e:
            logger.warning("Folder picker error: %s", e)
            return ""
    loop = asyncio.get_running_loop()
    chosen = await loop.run_in_executor(None, _pick)
    if not chosen:
        return {"ok": False, "path": ""}
    return {"ok": True, "path": str(Path(chosen))}


@app.post("/api/video/open-folder")
async def api_video_open_folder(payload: dict = Body(default={})):
    """Open the selected export folder in Windows File Explorer."""
    target = str(payload.get("path") or "").strip()
    if not target:
        target = str(Path.home() / "Videos")
    p = Path(target)
    if not p.exists():
        try:
            p.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            return {"ok": False, "error": str(e)}
    try:
        if os.name == "nt":
            os.startfile(str(p))
        else:
            subprocess.Popen(["xdg-open", str(p)])
        return {"ok": True, "path": str(p)}
    except Exception as e:
        return {"ok": False, "error": str(e)}

@app.post("/api/video/export")
def video_start_export(req: VideoExportRequest):
    all_jobs = store.list_jobs()
    if req.job_ids:
        wanted = set(req.job_ids)
        target_jobs = [j for j in all_jobs if j.get("id") in wanted]
    else:
        target_jobs = list(all_jobs)
    return video_manager.start_export(target_jobs, req.model_dump() if hasattr(req, "model_dump") else req.dict())


@app.post("/api/video/cancel")
def video_cancel_export():
    return video_manager.cancel()


@app.get("/api/video/status")
def video_export_status():
    return video_manager.get_status()


@app.get("/api/video/download/{job_id}")
def video_download_job(job_id: str):
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    out_dir = OUTPUTS_DIR / job_id
    if not out_dir.exists():
        raise HTTPException(status_code=404, detail="Exported video not found")
    vids = sorted(list(out_dir.glob("*.mp4")) + list(out_dir.glob("*.mov")), key=lambda x: x.stat().st_mtime, reverse=True)
    if not vids:
        raise HTTPException(status_code=404, detail="Exported video not found")
    mp4_path = vids[0]
    mtype = "video/quicktime" if mp4_path.suffix.lower() == ".mov" else "video/mp4"
    return FileResponse(
        str(mp4_path),
        media_type=mtype,
        headers={"Content-Disposition": _content_disposition_attachment(mp4_path.name)},
    )


@app.get("/api/video/download-all")
def video_download_all_zip():
    all_jobs = store.list_jobs()
    mp4_files = []
    for j in all_jobs:
        out_dir = OUTPUTS_DIR / j["id"]
        if not out_dir.exists():
            continue
        mp4s = sorted(out_dir.glob("*.mp4"), key=lambda x: x.stat().st_mtime, reverse=True)
        if mp4s:
            mp4_files.append((mp4s[0].name, mp4s[0]))
    if not mp4_files:
        raise HTTPException(status_code=400, detail="No exported MP4 files yet")
    buf = io.BytesIO()
    used_names = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for idx, (name, p) in enumerate(mp4_files, start=1):
            arcname = name
            if arcname in used_names:
                arcname = f"{Path(name).stem}_{idx}.mp4"
            used_names.add(arcname)
            zf.write(p, arcname=arcname)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="AI_Studio_Videos_MP4.zip"'},
    )


@app.get("/api/video/job-assets")
def video_job_assets():
    """Return SRT and AI Khmer MP3 readiness for every queued job."""
    items = []
    for j in store.list_jobs():
        jid = j["id"]
        stem = Path(j["filename"]).stem
        segs = j.get("segments") or []
        srt_count = len(segs)
        mp3_path = OUTPUTS_DIR / jid / f"{stem}.mp3"
        has_mp3 = mp3_path.exists() and mp3_path.stat().st_size > 0
        items.append({
            "id": jid,
            "filename": j["filename"],
            "has_srt": srt_count > 0,
            "srt_count": srt_count,
            "has_mp3": has_mp3,
            "mp3_url": f"/api/tts/download/{jid}" if has_mp3 else "",
        })
    return {"jobs": items}


@app.get("/api/video/subtitles/{job_id}")
def video_job_subtitles(job_id: str):
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"segments": job.get("segments") or []}


@app.get("/api/video/font-file")
def video_get_font_file(path: str):
    """Serve an installed system font file safely for live preview in Video Studio."""
    if not path:
        raise HTTPException(status_code=400, detail="Missing font path")
    p = Path(path).resolve()
    if p.suffix.lower() not in (".ttf", ".otf", ".ttc") or not p.exists() or not p.is_file():
        raise HTTPException(status_code=404, detail="Font not found")
    return FileResponse(str(p), media_type="font/ttf")


# ---------------------------------------------------------------------------
# Vocal Remover (UVR-MDX-NET Voc_FT + Silero VAD + FFmpeg MP3 | MVSEP DnR v3)
# ---------------------------------------------------------------------------

class VocalStartRequest(BaseModel):
    job_ids: Optional[List[str]] = None
    engine: str = "uvr_mdx_voc_ft"
    use_silero_vad: bool = True
    mvsep_token: str = ""


@app.post("/api/vocal/start")
def vocal_start(req: VocalStartRequest):
    all_jobs = store.list_jobs()
    if req.job_ids:
        wanted = set(req.job_ids)
        target_jobs = [j for j in all_jobs if j.get("id") in wanted]
    else:
        target_jobs = list(all_jobs)
    return vocal_manager.start_separation(
        target_jobs,
        {
            "engine": req.engine,
            "use_silero_vad": req.use_silero_vad,
            "mvsep_token": req.mvsep_token,
        },
    )


@app.post("/api/vocal/cancel")
def vocal_cancel():
    return vocal_manager.cancel()


@app.get("/api/vocal/status")
def vocal_status():
    return vocal_manager.get_status()


@app.get("/api/vocal/download/{job_id}/{stem_kind}")
def vocal_download_stem(job_id: str, stem_kind: str):
    allowed = {"no_voice", "vocals", "music", "sfx", "speech"}
    if stem_kind not in allowed:
        raise HTTPException(status_code=400, detail="Invalid stem kind")
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    stem = Path(job["filename"]).stem
    p = OUTPUTS_DIR / job_id / f"{stem}_{stem_kind}.mp3"
    if not p.exists():
        raise HTTPException(status_code=404, detail="MP3 stem not ready")
    return FileResponse(
        str(p),
        media_type="audio/mpeg",
        headers={"Content-Disposition": _content_disposition_attachment(p.name)},
    )


@app.get("/api/vocal/download-all")
def vocal_download_all_zip():
    all_jobs = store.list_jobs()
    mp3s = []
    for j in all_jobs:
        stem = Path(j["filename"]).stem
        p = OUTPUTS_DIR / j["id"] / f"{stem}_no_voice.mp3"
        if p.exists():
            mp3s.append((p.name, p))
    if not mp3s:
        raise HTTPException(status_code=400, detail="No removed-voice MP3 files yet")
    buf = io.BytesIO()
    used = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for idx, (name, p) in enumerate(mp3s, start=1):
            arc = name
            if arc in used:
                arc = f"{Path(name).stem}_{idx}.mp3"
            used.add(arc)
            zf.write(p, arcname=arc)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="Removed_Voice_BGM_MP3.zip"'},
    )


@app.get("/api/video/download-merged")
def video_download_merged():
    merged_dir = OUTPUTS_DIR / "_video_merged"
    if not merged_dir.exists():
        raise HTTPException(status_code=404, detail="Merged video not found")
    vids = sorted(list(merged_dir.glob("Merged_Video_*.mp4")) + list(merged_dir.glob("Merged_Video_*.mov")), key=lambda x: x.stat().st_mtime, reverse=True)
    if not vids:
        raise HTTPException(status_code=404, detail="Merged video not found")
    p = vids[0]
    mtype = "video/quicktime" if p.suffix.lower() == ".mov" else "video/mp4"
    return FileResponse(
        str(p),
        media_type=mtype,
        headers={"Content-Disposition": _content_disposition_attachment(p.name)},
    )


@app.post("/api/video/remove-voice")
def video_remove_voice_now(payload: Optional[dict] = None):
    all_jobs = store.list_jobs()
    wanted = set((payload or {}).get("job_ids") or [])
    target_jobs = [j for j in all_jobs if j.get("id") in wanted] if wanted else list(all_jobs)
    return video_manager.start_remove_voice(target_jobs)


@app.get("/api/video/remove-voice/status")
def video_remove_voice_status():
    return video_manager.get_rv_status()


@app.get("/api/video/clean-bg/{job_id}")
def video_get_clean_bg(job_id: str):
    p = OUTPUTS_DIR / job_id / ".clean_bg.wav"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Clean background audio not found")
    return FileResponse(str(p), media_type="audio/wav")


@app.post("/api/app/restart")
def restart_app():
    """Spawn a fresh instance of the desktop app and exit this process cleanly."""
    def _do_restart():
        import time
        time.sleep(0.55)
        try:
            cmd = [sys.executable] + sys.argv[1:] if getattr(sys, "frozen", False) else [sys.executable] + sys.argv
            creationflags = 0
            if os.name == "nt":
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            subprocess.Popen(
                cmd,
                cwd=str(BASE_DIR),
                close_fds=True,
                creationflags=creationflags,
            )
        except Exception as exc:
            _root_logger.exception("Failed to restart app: %s", exc)
        os._exit(0)

    threading.Thread(target=_do_restart, daemon=True).start()
    return {"ok": True}


@app.get("/api/projects/thumbnail/{name}")
def api_project_thumbnail(name: str):
    safe = _safe_project_name(name)
    proj_path = PROJECTS_DIR / f"{safe}.aisub"
    if not proj_path.exists():
        raise HTTPException(status_code=404, detail="Project not found")
    thumbs_dir = PROJECTS_DIR / "_thumbs"
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    thumb_path = thumbs_dir / f"{safe}.jpg"
    try:
        proj_mtime = proj_path.stat().st_mtime
        if thumb_path.exists() and thumb_path.stat().st_mtime >= proj_mtime and thumb_path.stat().st_size > 200:
            return FileResponse(str(thumb_path), media_type="image/jpeg")
        data = json.loads(proj_path.read_text(encoding="utf-8"))
        jobs_list = data.get("jobs") or []
        video_exts = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".ts", ".flv"}
        first_video = None
        for j in jobs_list:
            if not isinstance(j, dict):
                continue
            cand = str(j.get("input_path") or j.get("source_path") or "").strip()
            if cand and Path(cand).exists() and Path(cand).suffix.lower() in video_exts:
                first_video = cand
                break
        if not first_video:
            raise HTTPException(status_code=404, detail="No video thumbnail available")
        ff = shutil.which("ffmpeg")
        if not ff:
            from engine.video_studio import _find_ffmpeg
            ff = _find_ffmpeg()
        if not ff:
            raise HTTPException(status_code=404, detail="FFmpeg not found")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
        cmd = [
            ff, "-y", "-ss", "0.5", "-i", first_video,
            "-frames:v", "1", "-vf", "scale=360:-1", "-q:v", "4",
            str(thumb_path),
        ]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, creationflags=creationflags)
        if not thumb_path.exists() or thumb_path.stat().st_size < 100:
            # Fallback to frame at 0.0s for very short clips
            cmd[3] = "0.0"
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, creationflags=creationflags)
        if thumb_path.exists() and thumb_path.stat().st_size > 100:
            return FileResponse(str(thumb_path), media_type="image/jpeg")
    except HTTPException:
        raise
    except Exception:
        pass
    raise HTTPException(status_code=404, detail="Thumbnail generation failed")


from engine.updater import AppUpdater
app_updater = AppUpdater(current_version=APP_VERSION)


@app.get("/api/app/info")
def api_app_info():
    return {
        "ok": True,
        "version": APP_VERSION,
        "data_dir": str(DATA_DIR),
        "is_frozen": bool(getattr(sys, "frozen", False)),
        "update_manifest_url": (getattr(settings, "update_manifest_url", "") or UPDATE_MANIFEST_URL).strip(),
    }


@app.get("/api/update/check")
def api_update_check():
    url = (getattr(settings, "update_manifest_url", "") or UPDATE_MANIFEST_URL).strip()
    return app_updater.check(url)


@app.post("/api/update/install")
def api_update_install(payload: dict = Body(default={})):
    return app_updater.start_download_and_install(
        download_url=str(payload.get("download_url") or ""),
        expected_sha256=str(payload.get("sha256") or ""),
    )


@app.get("/api/update/status")
def api_update_status():
    return app_updater.get_status()
