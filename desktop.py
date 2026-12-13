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
        import faulthandler
        faulthandler.enable(file=f)   # if a native library crashes the process, still log where
    return home


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def running_clipforge(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=3) as r:
            return bool(json.loads(r.read().decode()).get("clipforge"))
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


class Engine:
    """The local server, started in a background thread. The first start after installing can take a while
    (Windows scans the new files), so the window opens at once and shows a 'Starting' screen meanwhile."""

    def __init__(self, port: int):
        self.port, self.srv, self.error = port, None, None
        self.thread = threading.Thread(target=self._run, daemon=True, name="clipforge-server")
        self.thread.start()

    def _run(self):
        try:
            import uvicorn

            import server  # noqa: imported after the environment is set

            self.srv = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=self.port,
                                                     log_level="warning", log_config=None))
            self.srv.run()
        except BaseException as e:  # keep the reason in the log
            import traceback
            traceback.print_exc()
            self.error = f"{type(e).__name__}: {e}"

    def wait(self, timeout: float = 300) -> bool:
        t0 = time.time()
        while time.time() - t0 < timeout:
            if running_clipforge(self.port):
                print(f"engine ready in {time.time() - t0:.1f}s")
                return True
            if not self.thread.is_alive():
                return False
            time.sleep(0.25)
        return False

    def stop(self):
        if self.srv is not None:
            self.srv.should_exit = True


SPLASH = """<!doctype html><html><body style="margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
background:#0F1217;color:#E9ECF1;font:15px 'Segoe UI',system-ui,sans-serif"><div style="text-align:center">
<div style="width:34px;height:34px;margin:0 auto 18px;border-radius:50%;border:3px solid rgba(255,255,255,.14);
border-top-color:#F5C04A;animation:s .8s linear infinite"></div><div id="m">Starting ClipForge…</div>
<div style="color:#8C95A6;font-size:13px;margin-top:6px" id="s">The first start after installing can take a minute.</div>
</div><style>@keyframes s{to{transform:rotate(360deg)}}</style></body></html>"""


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
    engine = None if already else Engine(port)
    log = home / "logs" / "clipforge.log"

    def boot(window=None):
        ok = True if engine is None else engine.wait()
        if ok:
            try:
                from engine import telemetry
                telemetry.track("app_opened")
            except Exception:
                pass
            if window is not None:
                window.load_url(url)
            else:
                webbrowser.open(url)
        elif window is not None:
            why = (engine.error or "it took too long to start").replace("<", "&lt;")
            window.evaluate_js(f"document.getElementById('m').textContent='ClipForge could not start';"
                               f"document.getElementById('s').innerHTML={json.dumps(why + '<br><br>Details: ' + str(log))};")

    try:
        if "--browser" in sys.argv:
            raise RuntimeError("browser requested")
        import webview

        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        win = webview.create_window("ClipForge", html=SPLASH, width=1440, height=920, min_size=(980, 680),
                                    background_color="#0F1217", js_api=Api())
        webview.start(boot, win, private_mode=False, storage_path=str(home / "webview"))
    except Exception as e:  # no WebView2 / no GUI: use the default browser
        print("window unavailable, using the browser:", e)
        boot(None)
        if engine is not None:
            try:
                while engine.thread.is_alive():
                    time.sleep(1)
            except KeyboardInterrupt:
                pass
    if engine is not None:
        engine.stop()
    os._exit(0)


if __name__ == "__main__":
    main()
