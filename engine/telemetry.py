"""Anonymous usage stats, strictly opt-in.

Nothing is sent unless (1) a PostHog key is set in engine/appinfo.py and (2) the person said yes on first launch.
What is sent: an event name, a random install id, the app version, the OS, whether a GPU is present, and a few
numbers (video length in minutes, how long a step took, clip count, chosen aspect ratio...).
Never sent: file names, titles, links, transcripts, frames, IP-derived location (geo lookup is switched off).
"""
from __future__ import annotations

import json
import os
import platform
import queue
import threading
import time
import urllib.request
import uuid
from pathlib import Path

from . import appinfo

_q: "queue.Queue[dict]" = queue.Queue(maxsize=500)
_worker: threading.Thread | None = None
_gpu: bool | None = None
_ALLOWED = (int, float, bool, str)


def _home() -> Path:
    from .pipeline import HOME
    return HOME


def _state_path() -> Path:
    return _home() / "telemetry.json"


def state() -> dict:
    p = _state_path()
    try:
        s = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        s = {}
    if not s.get("install_id"):
        s["install_id"] = str(uuid.uuid4())
        s.setdefault("consent", None)
        s["first_seen"] = int(time.time())
        _save(s)
    return s


def _save(s: dict):
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(s, indent=1), encoding="utf-8")


def available() -> bool:
    """Is there anywhere to send stats? (no key = the question is never asked)"""
    return bool(appinfo.POSTHOG_KEY) and os.environ.get("CLIPFORGE_MODE", "local") != "hosted"


def set_consent(yes: bool):
    s = state()
    s["consent"] = bool(yes)
    s["answered_at"] = int(time.time())
    _save(s)
    if yes:
        track("telemetry_opt_in")


def enabled() -> bool:
    return available() and state().get("consent") is True


def _has_gpu() -> bool:
    global _gpu
    if _gpu is None:
        try:
            import ctranslate2
            _gpu = ctranslate2.get_cuda_device_count() > 0
        except Exception:
            _gpu = False
    return _gpu


def track(event: str, **props):
    """Queue an event. Never blocks, never raises."""
    try:
        if not enabled():
            return
        clean = {k: v for k, v in props.items() if isinstance(v, _ALLOWED) and (not isinstance(v, str) or len(v) <= 40)}
        clean.update({
            "app_version": appinfo.VERSION,
            "os": f"{platform.system()} {platform.release()}"[:40],
            "gpu": _has_gpu(),
            "desktop": os.environ.get("CLIPFORGE_DESKTOP") == "1",
            "$geoip_disable": True,
            "$ip": "",
        })
        _q.put_nowait({"event": event, "properties": clean, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        _ensure_worker()
    except Exception:
        pass


def _ensure_worker():
    global _worker
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_run, daemon=True, name="telemetry")
        _worker.start()


def _run():
    while True:
        batch = [_q.get()]
        time.sleep(2)                      # gather anything else that happened in the same moment
        while not _q.empty() and len(batch) < 50:
            batch.append(_q.get_nowait())
        try:
            did = state()["install_id"]
            body = {"api_key": appinfo.POSTHOG_KEY,
                    "batch": [{**e, "distinct_id": did} for e in batch]}
            req = urllib.request.Request(appinfo.POSTHOG_HOST.rstrip("/") + "/batch/", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
            urllib.request.urlopen(req, timeout=10).read()
        except Exception:
            pass                            # offline: drop it, stats are best-effort
