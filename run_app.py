from __future__ import annotations

import ctypes
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
else:
    BASE_DIR = Path(__file__).resolve().parent
    BUNDLE_DIR = BASE_DIR

LOG_FILE = BASE_DIR / "data" / "startup_error.log"


def show_error_popup(title: str, message: str) -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        LOG_FILE.write_text(message, encoding="utf-8")
    except Exception:
        pass
    try:
        if sys.platform == "win32":
            ctypes.windll.user32.MessageBoxW(0, message[:1500], title, 0x10)
    except Exception:
        pass


def find_free_port(start: int = 8765) -> int:
    for port in range(start, start + 40):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return start


def wait_for_server(url: str, timeout: float = 25.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.25)
    return False


def find_app_browser() -> str | None:
    candidates = [
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        shutil.which("msedge"),
        shutil.which("chrome"),
    ]
    for c in candidates:
        if c and Path(c).exists():
            return str(c)
    return None


def main() -> None:
    os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--disable-features=CalculateNativeWinOcclusion")
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    import uvicorn
    from app import app

    port = find_free_port(8765)
    url = f"http://127.0.0.1:{port}"

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", log_config=None)
    server = uvicorn.Server(config)

    srv_thread = threading.Thread(target=server.run, daemon=True)
    srv_thread.start()

    ready = wait_for_server(f"{url}/api/jobs", timeout=25.0)
    if not ready:
        show_error_popup(
            "AI Subtitle Studio - Startup Error",
            f"Local server did not respond on {url}.\nPlease run launch.bat to inspect console output.",
        )
        server.should_exit = True
        return

    # 1. Prefer native Windows 11 WebView2 window (shows official .exe Icon on Taskbar, no browser globe!)
    try:
        import webview  # type: ignore

        if hasattr(webview, "settings") and isinstance(webview.settings, dict):
            webview.settings["ALLOW_DOWNLOADS"] = True

        class DesktopApi:
            def __init__(self) -> None:
                self._window = None
                self._last_save_dir = Path.home() / "Downloads"
                self._save_counters: dict[str, int] = {}

            def _next_unique_name(self, folder: Path, default_name: str) -> str:
                p = Path(default_name)
                stem = p.stem
                suffix = p.suffix
                candidate = default_name
                if not (folder / candidate).exists() and default_name not in self._save_counters:
                    self._save_counters[default_name] = 0
                    return candidate
                idx = max(1, self._save_counters.get(default_name, 0) + 1)
                while (folder / f"{stem}_{idx}{suffix}").exists():
                    idx += 1
                self._save_counters[default_name] = idx
                return f"{stem}_{idx}{suffix}"

            def pick_files(self) -> list[str]:
                if not self._window:
                    return []
                try:
                    dlg = webview.FileDialog.OPEN if hasattr(webview, "FileDialog") else webview.OPEN_DIALOG
                    result = self._window.create_file_dialog(
                        dlg,
                        allow_multiple=True,
                        file_types=(
                            "Media Files (*.mp4;*.mov;*.mkv;*.mp3;*.wav;*.m4a)",
                            "All Files (*.*)",
                        ),
                    )
                    return [str(p) for p in result] if result else []
                except Exception:
                    return []

            def save_download(self, rel_url: str, default_name: str, file_type_label: str = "All Files (*.*)") -> dict:
                if not self._window:
                    return {"ok": False, "error": "No window"}
                try:
                    save_dir = self._last_save_dir if self._last_save_dir.exists() else Path.home()
                    unique_default = self._next_unique_name(save_dir, default_name)
                    dlg = webview.FileDialog.SAVE if hasattr(webview, "FileDialog") else webview.SAVE_DIALOG
                    result = self._window.create_file_dialog(
                        dlg,
                        directory=str(save_dir),
                        save_filename=unique_default,
                        file_types=(file_type_label, "All Files (*.*)"),
                    )
                    if not result:
                        return {"ok": False, "cancelled": True}
                    out_path = result[0] if isinstance(result, (list, tuple)) else result
                    if not out_path:
                        return {"ok": False, "cancelled": True}
                    out_file = Path(out_path)
                    self._last_save_dir = out_file.parent
                    full_url = f"{url}{rel_url}"
                    with urllib.request.urlopen(full_url, timeout=120) as resp:
                        data = resp.read()
                    out_file.write_bytes(data)
                    return {"ok": True, "path": str(out_file)}
                except Exception as exc:
                    return {"ok": False, "error": str(exc)}

        api = DesktopApi()
        icon_path = BUNDLE_DIR / "static" / "app_icon.ico"
        win = webview.create_window(
            "AI Subtitle Studio",
            url,
            width=1420,
            height=860,
            min_size=(1100, 680),
            js_api=api,
        )
        api._window = win
        if icon_path.exists():
            webview.start(icon=str(icon_path))
        else:
            webview.start()
        server.should_exit = True
        time.sleep(0.3)
        return
    except Exception:
        pass

    # 2. Fallback to Edge/Chrome standalone --app window
    browser = find_app_browser()
    if browser:
        user_data = BASE_DIR / "data" / "app_window_profile"
        user_data.mkdir(parents=True, exist_ok=True)
        t_launch = time.perf_counter()
        proc = subprocess.Popen(
            [
                browser,
                f"--app={url}",
                "--window-size=1420,860",
                f"--user-data-dir={user_data}",
                "--no-first-run",
                "--no-default-browser-check",
            ]
        )
        proc.wait()
        if time.perf_counter() - t_launch < 2.0:
            try:
                while srv_thread.is_alive():
                    time.sleep(1.0)
            except KeyboardInterrupt:
                server.should_exit = True
        else:
            server.should_exit = True
            time.sleep(0.4)
    else:
        webbrowser.open(url)
        try:
            while srv_thread.is_alive():
                time.sleep(1.0)
        except KeyboardInterrupt:
            server.should_exit = True


if __name__ == "__main__":
    try:
        main()
    except Exception:
        err = traceback.format_exc()
        show_error_popup(
            "AI Subtitle Studio - Error",
            f"Could not start AI Subtitle Studio:\n\n{err}\n\nTry running Build_Official_EXE.bat or Install_Windows11_App.bat.",
        )
        sys.exit(1)
