import os
import socket
import threading
import time
import urllib.request
import webbrowser
import uvicorn


def _is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def _is_studio_running(host: str, port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/api/hardware", timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def _find_free_port(host: str, start_port: int = 8765, max_tries: int = 20) -> int:
    for p in range(start_port, start_port + max_tries):
        if not _is_port_in_use(host, p):
            return p
    return 0


def _open_browser(url: str) -> None:
    time.sleep(1.2)
    webbrowser.open(url)


if __name__ == "__main__":
    os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
    host = "127.0.0.1"
    default_port = 8765

    if _is_port_in_use(host, default_port) and _is_studio_running(host, default_port):
        url = f"http://{host}:{default_port}"
        print(f"AI Subtitle Studio is already running at {url} — opening browser...")
        webbrowser.open(url)
    else:
        port = _find_free_port(host, default_port)
        url = f"http://{host}:{port}"
        print("=" * 60)
        print(f"AI Subtitle Studio running at: {url}")
        print("DO NOT CLOSE THIS WINDOW while using the application.")
        print("=" * 60)
        threading.Thread(target=_open_browser, args=(url,), daemon=True).start()
        uvicorn.run("app:app", host=host, port=port, reload=False, workers=1)
