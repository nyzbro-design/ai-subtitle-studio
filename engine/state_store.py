from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


def _natural_sort_key(filename: str):
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", filename)]


class StateStore:
    """SQLite persistence for jobs, strict ordering, chunk checkpoints, and resume."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    input_path TEXT NOT NULL,
                    file_size_bytes INTEGER NOT NULL DEFAULT 0,
                    duration_sec REAL NOT NULL DEFAULT 0.0,
                    source_lang TEXT NOT NULL DEFAULT 'auto',
                    target_lang TEXT NOT NULL DEFAULT 'km',
                    status TEXT NOT NULL DEFAULT 'queued',
                    progress REAL NOT NULL DEFAULT 0.0,
                    stage TEXT NOT NULL DEFAULT 'Ready',
                    error TEXT DEFAULT '',
                    srt_path TEXT DEFAULT '',
                    source_srt_path TEXT DEFAULT '',
                    exported_video_path TEXT DEFAULT '',
                    model_used TEXT DEFAULT '',
                    device_used TEXT DEFAULT '',
                    compute_type_used TEXT DEFAULT '',
                    encoder_used TEXT DEFAULT '',
                    realtime_factor REAL DEFAULT 0.0,
                    total_chunks INTEGER NOT NULL DEFAULT 0,
                    completed_chunks INTEGER NOT NULL DEFAULT 0,
                    order_index INTEGER NOT NULL DEFAULT 0,
                    segments_json TEXT DEFAULT '[]',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chunk_checkpoints (
                    job_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    start_offset REAL NOT NULL,
                    end_offset REAL NOT NULL,
                    segments_json TEXT NOT NULL,
                    PRIMARY KEY (job_id, chunk_index),
                    FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
                );
                """
            )
            # Safe migration for existing DBs
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)").fetchall()}
            if "order_index" not in cols:
                conn.execute("ALTER TABLE jobs ADD COLUMN order_index INTEGER NOT NULL DEFAULT 0")

    def create_job(self, job: Dict[str, Any]) -> None:
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT COALESCE(MAX(order_index), 0) AS mx FROM jobs").fetchone()
            next_order = int(row["mx"]) + 1 if row else 1
            conn.execute(
                """
                INSERT INTO jobs (
                    id, filename, input_path, file_size_bytes, duration_sec,
                    source_lang, target_lang, status, progress, stage,
                    order_index, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job["id"],
                    job["filename"],
                    job["input_path"],
                    job.get("file_size_bytes", 0),
                    job.get("duration_sec", 0.0),
                    job.get("source_lang", "auto"),
                    job.get("target_lang", "km"),
                    job.get("status", "queued"),
                    job.get("progress", 0.0),
                    job.get("stage", "Ready"),
                    next_order,
                    now,
                    now,
                ),
            )

    def update_job(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [job_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", vals)

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return self._row_to_dict(row) if row else None

    def list_jobs(self, limit: int = 500) -> List[Dict[str, Any]]:
        """Always return jobs in strict order_index ASC, created_at ASC."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY order_index ASC, created_at ASC LIMIT ?",
                (limit,),
            ).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def move_job(self, job_id: str, direction: str) -> None:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, order_index FROM jobs ORDER BY order_index ASC, created_at ASC"
            ).fetchall()
            ids = [r["id"] for r in rows]
            if job_id not in ids:
                return
            idx = ids.index(job_id)
            if direction == "up" and idx > 0:
                ids[idx - 1], ids[idx] = ids[idx], ids[idx - 1]
            elif direction == "down" and idx < len(ids) - 1:
                ids[idx + 1], ids[idx] = ids[idx], ids[idx + 1]
            for new_idx, jid in enumerate(ids, start=1):
                conn.execute("UPDATE jobs SET order_index = ? WHERE id = ?", (new_idx, jid))

    def reorder_jobs(self, ordered_ids: List[str]) -> None:
        with self._lock, self._connect() as conn:
            for new_idx, jid in enumerate(ordered_ids, start=1):
                conn.execute("UPDATE jobs SET order_index = ? WHERE id = ?", (new_idx, jid))

    def sort_jobs_natural(self) -> None:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT id, filename FROM jobs").fetchall()
            sorted_rows = sorted(rows, key=lambda r: _natural_sort_key(r["filename"]))
            for new_idx, r in enumerate(sorted_rows, start=1):
                conn.execute("UPDATE jobs SET order_index = ? WHERE id = ?", (new_idx, r["id"]))

    def delete_job(self, job_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM chunk_checkpoints WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    def save_chunk_checkpoint(
        self,
        job_id: str,
        chunk_index: int,
        start_offset: float,
        end_offset: float,
        segments: List[Dict[str, Any]],
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO chunk_checkpoints
                (job_id, chunk_index, start_offset, end_offset, segments_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    chunk_index,
                    start_offset,
                    end_offset,
                    json.dumps(segments, ensure_ascii=False),
                ),
            )

    def get_chunk_checkpoints(self, job_id: str) -> Dict[int, List[Dict[str, Any]]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT chunk_index, segments_json FROM chunk_checkpoints WHERE job_id = ? ORDER BY chunk_index ASC",
                (job_id,),
            ).fetchall()
            out: Dict[int, List[Dict[str, Any]]] = {}
            for r in rows:
                out[int(r["chunk_index"])] = json.loads(r["segments_json"])
            return out

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        try:
            d["segments"] = json.loads(d.pop("segments_json", "[]") or "[]")
        except Exception:
            d["segments"] = []
        return d

    def export_all_rows(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM jobs ORDER BY order_index ASC, created_at ASC").fetchall()
            return [dict(r) for r in rows]

    def replace_all_rows(self, rows: List[Dict[str, Any]]) -> None:
        with self._lock, self._connect() as conn:
            valid_cols = [r["name"] for r in conn.execute("PRAGMA table_info(jobs)").fetchall()]
            conn.execute("DELETE FROM jobs")
            for row in rows or []:
                if not isinstance(row, dict) or not row.get("id") or not row.get("filename"):
                    continue
                cols = [c for c in valid_cols if c in row]
                if not cols:
                    continue
                placeholders = ", ".join(["?"] * len(cols))
                col_sql = ", ".join(cols)
                conn.execute(
                    f"INSERT OR REPLACE INTO jobs ({col_sql}) VALUES ({placeholders})",
                    [row[c] for c in cols],
                )
