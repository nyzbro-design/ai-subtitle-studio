from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import threading
import urllib.request
from pathlib import Path
from typing import Any, Dict, Tuple


def _parse_ver(v: str) -> Tuple[int, ...]:
    cleaned = str(v or "").strip().lstrip("vV")
    parts = []
    for tok in cleaned.split("."):
        digits = "".join(ch for ch in tok if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:4])


def _is_newer(remote_v: str, local_v: str) -> bool:
    return _parse_ver(remote_v) > _parse_ver(local_v)


class AppUpdater:
    def __init__(self, current_version: str) -> None:
        self.current_version = current_version
        self._lock = threading.Lock()
        self.state: Dict[str, Any] = {
            "status": "idle",  # idle | checking | up_to_date | available | downloading | installing | error
            "pct": 0,
            "msg": "",
            "latest_version": current_version,
            "download_url": "",
            "sha256": "",
            "notes": "",
            "error": "",
        }

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self.state)

    def check(self, manifest_url: str, timeout: float = 8.0) -> Dict[str, Any]:
        url = (manifest_url or "").strip()
        if not url:
            return {
                "ok": True,
                "configured": False,
                "update_available": False,
                "current_version": self.current_version,
                "latest_version": self.current_version,
            }
        with self._lock:
            self.state["status"] = "checking"
            self.state["error"] = ""
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "AI-Subtitle-Studio-Updater/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8-sig", errors="replace").lstrip("\ufeff").strip()
            data = json.loads(raw)
            latest = str(data.get("version") or "").strip()
            dl_url = str(data.get("download_url") or data.get("url") or "").strip()
            sha256 = str(data.get("sha256") or "").strip().lower()
            notes = str(data.get("notes") or "").strip()
            available = bool(latest and dl_url and _is_newer(latest, self.current_version))
            with self._lock:
                self.state.update({
                    "status": "available" if available else "up_to_date",
                    "latest_version": latest or self.current_version,
                    "download_url": dl_url,
                    "sha256": sha256,
                    "notes": notes,
                    "msg": f"New version v{latest} available" if available else "Up to date",
                    "error": "",
                })
            return {
                "ok": True,
                "configured": True,
                "update_available": available,
                "current_version": self.current_version,
                "latest_version": latest or self.current_version,
                "download_url": dl_url,
                "sha256": sha256,
                "notes": notes,
            }
        except Exception as exc:
            with self._lock:
                self.state.update({"status": "error", "error": str(exc), "msg": str(exc)})
            return {"ok": False, "configured": True, "update_available": False, "error": str(exc)}

    def start_download_and_install(self, download_url: str = "", expected_sha256: str = "") -> Dict[str, Any]:
        with self._lock:
            if self.state.get("status") in ("downloading", "installing"):
                return {"ok": False, "error": "Update is already in progress"}
            dl = (download_url or self.state.get("download_url") or "").strip()
            sha = (expected_sha256 or self.state.get("sha256") or "").strip().lower()
            if not dl:
                return {"ok": False, "error": "Missing update download URL"}
            self.state.update({"status": "downloading", "pct": 1, "msg": "Downloading update...", "error": ""})

        def _worker() -> None:
            tmp_exe = Path(tempfile.gettempdir()) / "AI_Subtitle_Studio_Update_Setup.exe"
            try:
                req = urllib.request.Request(dl, headers={"User-Agent": "AI-Subtitle-Studio-Updater/1.0"})
                hasher = hashlib.sha256()
                with urllib.request.urlopen(req, timeout=120) as resp:
                    total = int(resp.headers.get("Content-Length") or 0)
                    done = 0
                    with open(tmp_exe, "wb") as out:
                        while True:
                            chunk = resp.read(1024 * 256)
                            if not chunk:
                                break
                            out.write(chunk)
                            hasher.update(chunk)
                            done += len(chunk)
                            pct = int(min(98, (done / total) * 100)) if total > 0 else 50
                            with self._lock:
                                self.state["pct"] = pct
                                self.state["msg"] = f"Downloading update... {pct}%"
                actual_sha = hasher.hexdigest().lower()
                if sha and actual_sha != sha:
                    try:
                        tmp_exe.unlink(missing_ok=True)
                    except Exception:
                        pass
                    with self._lock:
                        self.state.update({
                            "status": "error",
                            "pct": 0,
                            "error": "Update verification failed (SHA-256 mismatch).",
                            "msg": "Update verification failed (SHA-256 mismatch).",
                        })
                    return
                with self._lock:
                    self.state.update({"status": "installing", "pct": 100, "msg": "Installing update & restarting..."})
                if os.name == "nt":
                    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                    subprocess.Popen(
                        [
                            str(tmp_exe),
                            "/VERYSILENT",
                            "/SUPPRESSMSGBOXES",
                            "/NORESTART",
                            "/CLOSEAPPLICATIONS",
                            "/RESTARTAPPLICATIONS",
                        ],
                        close_fds=True,
                        creationflags=flags,
                    )
                    import time
                    time.sleep(0.8)
                    os._exit(0)
                else:
                    with self._lock:
                        self.state.update({"status": "idle", "msg": "Update downloaded (Windows required to install)."})
            except Exception as exc:
                with self._lock:
                    self.state.update({"status": "error", "pct": 0, "error": str(exc), "msg": f"Update error: {exc}"})

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True}
