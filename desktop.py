"""ClipForge desktop app: runs the local server in the background and shows it in its own window.

    python desktop.py            # development
    ClipForge.exe                # the installed app (built by build_windows.bat)

The installed app keeps projects, settings and renders per user (from the repo it uses ./workspace):
    Windows  %LOCALAPPDATA%\\ClipForge
    macOS    ~/Library/Application Support/ClipForge
    Linux    ~/.local/share/clipforge
"""
from __future__ import annotations

import json
import multiprocessing
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent


def data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "ClipForge"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "ClipForge"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "clipforge"
    base.mkdir(parents=True, exist_ok=True)
    return base


def prepare_environment() -> Path:
    # installed app: per-user folder.  Running from the repo: the repo's workspace, same as run.bat
    home = data_dir() if FROZEN else Path(os.environ.get("CLIPFORGE_HOME") or APP_DIR / "workspace")
    home.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("CLIPFORGE_HOME", str(home))
    os.environ["CLIPFORGE_MODE"] = "local"
    os.environ["CLIPFORGE_DESKTOP"] = "1"
    for name, readme in () if not FROZEN else (("music", "Put royalty-free music here (mp3, m4a, wav). It shows up in the Effects tab.\n"),
                         ("brand", "Put logo PNGs here (transparent background works best). They show up in the Effects tab.\n")):
        d = home / name
        d.mkdir(exist_ok=True)
        if not (d / "README.txt").exists():
            (d / "README.txt").write_text(readme, encoding="utf-8")
        os.environ.setdefault(f"CLIPFORGE_{name.upper()}_DIR", str(d))
    # ffmpeg and deno ship in bin/ next to the app; put them first on PATH
    bin_dir = APP_DIR / "bin"
    if bin_dir.exists():
        os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
    # a windowed app has no console: send output to a log file instead
    if sys.stdout is None or sys.stderr is None or FROZEN:
        logs = home / "logs"
        logs.mkdir(exist_ok=True)
        f = open(logs / "clipforge.log", "a", encoding="utf-8", buffering=1)
        f.write(f"\n--- start {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        sys.stdout = sys.stderr = f
    return home


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def running_clipforge(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as r:
            return "ffmpeg" in json.loads(r.read().decode())
    except Exception:
        return False


def pick_port() -> tuple[int, bool]:
    """(port, already_running)"""
    if running_clipforge(8765):
        return 8765, True
    for p in [8765] + list(range(8766, 8800)):
        if port_free(p):
            return p, False
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1], False


def start_server(port: int):
    import uvicorn

    import server  # noqa: imported after the environment is set

    cfg = uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="warning", log_config=None)
    srv = uvicorn.Server(cfg)
    t = threading.Thread(target=srv.run, daemon=True, name="clipforge-server")
    t.start()
    for _ in range(300):  # up to 30 s
        if running_clipforge(port):
            return srv, t
        if not t.is_alive():
            break
        time.sleep(0.1)
    raise RuntimeError("The ClipForge engine didn't start. See the log in your ClipForge data folder.")


class Api:
    """Called from the page as window.pywebview.api.<name>(...)"""

    def open_external(self, url: str):
        if isinstance(url, str) and url.startswith(("https://", "http://")):
            webbrowser.open(url)

    def open_folder(self, path: str):
        p = Path(path)
        if p.exists():
            if sys.platform == "win32":
                os.startfile(str(p))  # noqa
            elif sys.platform == "darwin":
                os.system(f'open "{p}"')
            else:
                os.system(f'xdg-open "{p}"')


def main():
    multiprocessing.freeze_support()
    if "--version" in sys.argv:
        from engine.appinfo import VERSION
        print(VERSION)
        return
    home = prepare_environment()
    port, already = pick_port()
    url = f"http://127.0.0.1:{port}/"
    srv = None
    if not already:
        srv, _ = start_server(port)
        try:
            from engine import telemetry
            telemetry.track("app_opened")
        except Exception:
            pass
    try:
        if "--browser" in sys.argv:
            raise RuntimeError("browser requested")
        import webview

        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        webview.create_window("ClipForge", url, width=1440, height=920, min_size=(980, 680),
                              background_color="#0F1217", js_api=Api())
        webview.start(private_mode=False, storage_path=str(home / "webview"))
    except Exception as e:  # no WebView2 / no GUI: fall back to the default browser
        print("window unavailable, opening the browser:", e)
        webbrowser.open(url)
        if srv is not None:
            try:
                while True:
                    time.sleep(3600)
            except KeyboardInterrupt:
                pass
    if srv is not None:
        srv.should_exit = True
    os._exit(0)


if __name__ == "__main__":
    main()
