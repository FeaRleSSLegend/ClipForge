"""ClipForge server.
Local:  python server.py              -> http://127.0.0.1:8765  (you are the admin, no limits)
Hosted: CLIPFORGE_MODE=hosted python server.py --no-browser   (accounts + limited guests; see deploy/README.md)"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
import time
import traceback
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def _load_dotenv(path: Path):
    """KEY=VALUE lines from .env (optional). Real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")   # before the engine reads CLIPFORGE_HOME etc.

from engine import appinfo, auth as authmod, captions, fx, grade, llm, pipeline, render, telemetry  # noqa: E402
from engine.transcribe import all_words  # noqa: E402
from engine.util import FONTS_DIR, ffmpeg_bin, read_json, run  # noqa: E402

app = FastAPI(title="ClipForge")
analysis_pool = ThreadPoolExecutor(max_workers=1)
render_pool = ThreadPoolExecutor(max_workers=int(os.environ.get("CLIPFORGE_RENDER_WORKERS", "1")))
JOBS: dict[str, dict] = {}
JLOCK = threading.Lock()


MODE = os.environ.get("CLIPFORGE_MODE", "local").lower()          # local | hosted
LOCAL = MODE != "hosted"
TRUST_PROXY = os.environ.get("CLIPFORGE_TRUST_PROXY", "0" if LOCAL else "1") == "1"
SECURE_COOKIES = os.environ.get("CLIPFORGE_SECURE_COOKIES", "0" if LOCAL else "1") == "1"
AUTH = authmod.Auth(pipeline.HOME / "clipforge.db")


# ---------------- who is asking ----------------
def _ip(req: Request) -> str:
    if TRUST_PROXY:
        f = req.headers.get("x-forwarded-for", "")
        if f:   # the last entry is the one our own proxy (Caddy) added; earlier ones can be forged by the client
            return f.split(",")[-1].strip()[:64]
    return (req.client.host if req.client else "")[:64]


@app.middleware("http")
async def identify(request: Request, call_next):
    user = AUTH.session_user(request.cookies.get("cf_session"))
    gid = request.cookies.get("cf_guest")
    new_gid = None
    if user:
        owner, role = f"u:{user['id']}", user["role"]
    elif LOCAL and _ip(request) in ("127.0.0.1", "::1", "localhost"):
        owner, role = "local", "admin"          # your own machine: no sign-in needed, no limits
    else:
        if not authmod.valid_guest_id(gid):
            gid = new_gid = authmod.new_guest_id()
        owner, role = f"g:{gid}", "guest"
    request.state.who = {"owner": owner, "role": role, "user": user, "ip": _ip(request), "guest": gid}
    resp = await call_next(request)
    if new_gid:
        resp.set_cookie("cf_guest", new_gid, max_age=365 * 86400, httponly=True, samesite="lax", secure=SECURE_COOKIES)
    return resp


def who(request: Request) -> dict:
    return request.state.who


def _limits(w: dict) -> dict:
    return authmod.limits_for(w["role"], pipeline.load_config().get("limits"))


def _visible(w: dict):
    def ok(m: dict) -> bool:
        o = m.get("owner") or "local"
        return o == w["owner"] or (w["role"] == "admin" and o == "local")
    return ok


def _own(pid: str, w: dict) -> dict:
    """The project's meta, if this person may use it (404 otherwise, so ids can't be probed)."""
    try:
        m = pipeline.get_meta(pid)
    except ValueError:
        m = None
    if not m or not _visible(w)(m):
        raise HTTPException(404, "No such project")
    return m


def _need_admin(w: dict):
    if w["role"] != "admin":
        raise HTTPException(403, "Only the admin can do that")


def _check_quota(w: dict, kind: str, n: int = 1):
    lim = _limits(w)[kind]
    used = AUTH.used(w["owner"], kind, w["ip"] if w["role"] == "guest" else None)
    if used + n > lim:
        what = {"projects": "new video", "renders": "render"}[kind] + ("" if lim == 1 else "s")
        tip = " Create a free account to get more." if w["role"] == "guest" else " Try again tomorrow."
        raise HTTPException(429, f"You've reached today's limit of {lim} {what}.{tip}")


def _job_update(jid, **kw):
    with JLOCK:
        JOBS[jid].update(kw)


# ---------------- health / options / config ----------------
@app.get("/api/ping")
def ping():
    """Instant 'I'm up' for the desktop launcher (health does real checks and can be slow on first run)."""
    return {"clipforge": True, "version": appinfo.VERSION}


@app.get("/api/health")
def health():
    h = {"ffmpeg": False, "libass": False, "whisper": False, "yt_dlp": False, "cuda": False, "ollama": []}
    try:
        ff = ffmpeg_bin()
        h["ffmpeg"] = True
        out = run([ff, "-hide_banner", "-filters"], check=False).stdout.decode("utf-8", "replace")
        h["libass"] = " subtitles " in out
    except Exception as e:
        h["ffmpeg_error"] = str(e)
    try:
        import faster_whisper  # noqa: F401

        h["whisper"] = True
        try:
            import ctranslate2

            h["cuda"] = ctranslate2.get_cuda_device_count() > 0
        except Exception:
            pass
    except Exception:
        pass
    try:
        import yt_dlp  # noqa: F401

        h["yt_dlp"] = True
    except Exception:
        pass
    h["ollama"] = llm.ollama_models()
    return h


# ---------------- accounts ----------------
class Creds(BaseModel):
    email: str
    password: str
    name: str = ""


def _start_session(resp: Response, w: dict, user: dict) -> dict:
    tok = AUTH.new_session(user["id"])
    resp.set_cookie("cf_session", tok, max_age=authmod.SESSION_DAYS * 86400, httponly=True, samesite="lax",
                    secure=SECURE_COOKIES)
    # anything made as a guest moves into the account
    if w["role"] == "guest" and w.get("guest"):
        for m in pipeline.list_projects(lambda m: m.get("owner") == f"g:{w['guest']}"):
            pipeline.update_meta(m["id"], owner=f"u:{user['id']}")
    return {"user": user}


@app.post("/api/auth/signup")
def signup(c: Creds, response: Response, w: dict = Depends(who)):
    try:
        u = AUTH.signup(c.email, c.password, c.name, w["ip"])
    except authmod.AuthError as e:
        raise HTTPException(e.code, str(e))
    return _start_session(response, w, u)


@app.post("/api/auth/login")
def login(c: Creds, response: Response, w: dict = Depends(who)):
    try:
        u = AUTH.login(c.email, c.password, w["ip"])
    except authmod.AuthError as e:
        raise HTTPException(e.code, str(e))
    return _start_session(response, w, u)


@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    AUTH.end_session(request.cookies.get("cf_session"))
    response.delete_cookie("cf_session")
    return {"ok": True}


class PwChange(BaseModel):
    old: str
    new: str


@app.post("/api/auth/password")
def change_password(p: PwChange, response: Response, w: dict = Depends(who)):
    if not w["user"]:
        raise HTTPException(401, "Sign in first")
    try:
        AUTH.change_password(w["user"]["id"], p.old, p.new)   # signs out every other device
    except authmod.AuthError as e:
        raise HTTPException(e.code, str(e))
    return _start_session(response, w, w["user"])


@app.get("/api/me")
def me(w: dict = Depends(who)):
    lim = _limits(w)
    ipk = w["ip"] if w["role"] == "guest" else None
    return {"user": w["user"], "role": w["role"], "mode": MODE, "local": w["owner"] == "local",
            "limits": lim, "used": {k: AUTH.used(w["owner"], k, ipk) for k in ("projects", "renders")}}


# ---------------- desktop: usage stats consent, update check, app info ----------------
@app.get("/api/app")
def app_info(w: dict = Depends(who)):
    t = telemetry.state() if w["owner"] == "local" else {}
    return {"version": appinfo.VERSION, "desktop": os.environ.get("CLIPFORGE_DESKTOP") == "1",
            "feedback_url": appinfo.FEEDBACK_URL, "download_url": appinfo.DOWNLOAD_URL,
            "stats_available": w["owner"] == "local" and telemetry.available(),
            "stats_consent": t.get("consent"), "data_dir": str(pipeline.HOME) if w["owner"] == "local" else ""}


class Consent(BaseModel):
    yes: bool


@app.post("/api/app/stats")
def set_stats(c: Consent, w: dict = Depends(who)):
    if w["owner"] != "local":
        raise HTTPException(403, "Only on your own computer")
    telemetry.set_consent(c.yes)
    return {"stats_consent": c.yes}


_UPDATE = {"t": 0.0, "data": None}


@app.get("/api/app/update")
def update_check():
    """Newest release on GitHub (cached 6 h). Quietly says 'no update' when offline or the repo is private."""
    if time.time() - _UPDATE["t"] < 6 * 3600 and _UPDATE["data"] is not None:
        return _UPDATE["data"]
    out = {"current": appinfo.VERSION, "latest": None, "update": False, "url": appinfo.DOWNLOAD_URL, "notes": ""}
    try:
        import urllib.request
        req = urllib.request.Request(appinfo.UPDATE_URL, headers={"Accept": "application/vnd.github+json",
                                                                  "User-Agent": "ClipForge/" + appinfo.VERSION})
        with urllib.request.urlopen(req, timeout=6) as r:
            rel = json.loads(r.read().decode())
        tag = str(rel.get("tag_name", "")).lstrip("vV")

        def parts(v):
            return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)
        out.update(latest=tag, update=parts(tag) > parts(appinfo.VERSION), url=rel.get("html_url") or out["url"],
                   notes=str(rel.get("body") or "")[:600])
    except Exception:
        pass
    _UPDATE.update(t=time.time(), data=out)
    return out


@app.get("/api/gpu")
def gpu_status(w: dict = Depends(who)):
    from engine import gpupack
    return gpupack.status()


@app.post("/api/gpu/install")
def gpu_install(w: dict = Depends(who)):
    if w["owner"] != "local":
        raise HTTPException(403, "Only on your own computer")
    from engine import gpupack
    gpupack.install_async()
    return gpupack.status()


@app.get("/api/options")
def options():
    return {
        "aspects": list(captions.ASPECTS.keys()),
        "caption_styles": {k: {"label": v["label"], "font": v["font"], "color": v["color"], "highlight": v.get("highlight"),
                               "upper": v["upper"], "box": v.get("box", False)} for k, v in captions.CAPTION_STYLES.items()},
        "hook_styles": captions.HOOK_STYLES,
        "grades": {k: v["label"] for k, v in grade.PRESETS.items()},
        "face_detector": _face_kind(),
        "music": render.list_music(),
        "logos": render.list_logos(),
        "brand_dir": str(render.BRAND_DIR) if LOCAL else "",
        "music_dir": str(render.MUSIC_DIR) if LOCAL else "",
        "defaults": render.DEFAULTS,
    }


def _face_kind():
    try:
        from engine.vision import FaceDetector

        return FaceDetector(pipeline.CACHE).kind
    except Exception as e:
        return f"error: {e}"


@app.get("/api/config")
def get_config(w: dict = Depends(who)):
    _need_admin(w)
    c = pipeline.load_config()
    c["llm"] = {**c["llm"], "anthropic_key": "•••" if c["llm"].get("anthropic_key") else "",
                "openai_key": "•••" if c["llm"].get("openai_key") else ""}
    return c


@app.post("/api/config")
def set_config(cfg: dict, w: dict = Depends(who)):
    _need_admin(w)
    cfg.pop("limits", None) if not LOCAL else None
    l = cfg.get("llm") or {}
    for k in ("anthropic_key", "openai_key"):
        if l.get(k) == "•••":
            l.pop(k)
    return pipeline.save_config(cfg) and get_config(w)


# ---------------- projects ----------------
class NewProject(BaseModel):
    source: str
    opts: dict | None = None


@app.get("/api/projects")
def projects(w: dict = Depends(who)):
    return pipeline.list_projects(_visible(w))


def _safe_opts(opts: dict | None, w: dict) -> dict:
    o = dict(opts or {})
    if w["role"] != "admin":   # heavy models are an admin choice on a shared server
        o.pop("whisper_model", None)
    return o


@app.post("/api/projects")
def new_project(p: NewProject, w: dict = Depends(who)):
    from engine import ingest
    src = p.source.strip().strip('"')
    if not src:
        raise HTTPException(400, "Paste a link or upload a video")
    if not ingest.is_url(src) and (w["role"] != "admin" or not LOCAL):
        raise HTTPException(400, "Paste a video link (http/https), or use Upload for a file from your computer.")
    _check_quota(w, "projects")
    m = pipeline.create_project(src, _safe_opts(p.opts, w))
    pipeline.update_meta(m["id"], owner=w["owner"], max_minutes=_limits(w)["max_minutes"])
    AUTH.record(w["owner"], w["ip"], "projects")
    analysis_pool.submit(pipeline.analyze, m["id"])
    return pipeline.get_meta(m["id"])


@app.post("/api/projects/upload")
async def upload(file: UploadFile = File(...), opts: str = Form("{}"), w: dict = Depends(who)):
    _check_quota(w, "projects")
    lim = _limits(w)
    name = re.sub(r"[^\w.\- ]", "_", file.filename or "video.mp4")[-120:]
    try:
        o = json.loads(opts or "{}")
    except Exception:
        o = {}
    m = pipeline.create_project(name, _safe_opts(o, w))
    pipeline.update_meta(m["id"], owner=w["owner"], max_minutes=lim["max_minutes"])
    d = pipeline.pdir(m["id"])
    dest = d / ("upload_" + name)
    cap, n = lim["max_upload_mb"] * 1024 * 1024, 0
    with open(dest, "wb") as f:
        while chunk := await file.read(8 * 1024 * 1024):
            n += len(chunk)
            if n > cap:
                f.close()
                pipeline.delete_project(m["id"])
                raise HTTPException(413, f"That file is over your {lim['max_upload_mb'] // 1024 or 1} GB upload limit.")
            f.write(chunk)
    AUTH.record(w["owner"], w["ip"], "projects")
    pipeline.update_meta(m["id"], video_path=str(dest), title=Path(name).stem, source_meta={"title": Path(name).stem})
    analysis_pool.submit(pipeline.analyze, m["id"])
    return pipeline.get_meta(m["id"])


_FRAMING_STARTED: set = set()


def _ensure_framing(pid: str, force: bool = False):
    """Plan the camera for every clip in the background (once per server run, or after a re-scan)."""
    if force or pid not in _FRAMING_STARTED:
        _FRAMING_STARTED.add(pid)
        threading.Thread(target=pipeline.precompute_framing, args=(pid,), daemon=True).start()


@app.get("/api/projects/{pid}")
def project(pid: str, w: dict = Depends(who)):
    m = _own(pid, w)
    if m.get("status") == "ready":
        _ensure_framing(pid)
    m["clips"] = pipeline.get_clips(pid)
    m["renders"] = _renders(pid)
    return m


@app.delete("/api/projects/{pid}")
def delete(pid: str, w: dict = Depends(who)):
    _own(pid, w)
    pipeline.delete_project(pid)
    return {"ok": True}


@app.post("/api/projects/{pid}/retry")
def retry(pid: str, w: dict = Depends(who)):
    _own(pid, w)
    pipeline.update_meta(pid, status="queued", error=None, message="Retrying")
    analysis_pool.submit(pipeline.analyze, pid)
    return {"ok": True}


@app.post("/api/projects/{pid}/rescan")
def rescan(pid: str, opts: dict, w: dict = Depends(who)):
    m = _own(pid, w)
    opts = _safe_opts(opts, w)
    if not m or m.get("status") != "ready":
        raise HTTPException(400, "Project is not ready")
    pipeline.update_meta(pid, opts={**(m.get("opts") or {}), **opts})
    t0 = time.time()
    clips = pipeline.find_and_save(pid, opts)
    pipeline.update_meta(pid, stage="done", progress=1.0, message="Clips ready")
    _ensure_framing(pid, force=True)
    return {"clips": clips, "seconds": round(time.time() - t0, 1)}


@app.get("/api/projects/{pid}/video")
def video(pid: str, w: dict = Depends(who)):
    m = _own(pid, w)
    if not m or not m.get("video_path") or not os.path.exists(m["video_path"]):
        raise HTTPException(404)
    return FileResponse(m["video_path"], media_type="video/mp4")


@app.get("/api/projects/{pid}/thumb/{cid}.jpg")
def thumb(pid: str, cid: str, w: dict = Depends(who)):
    _own(pid, w)
    if not re.fullmatch(r"c\d+", cid):
        raise HTTPException(400)
    f = pipeline.pdir(pid) / "thumbs" / f"{cid}.jpg"
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="image/jpeg")


@app.get("/api/projects/{pid}/words")
def words(pid: str, start: float = 0, end: float = 1e9, w: dict = Depends(who)):
    _own(pid, w)
    tr = read_json(pipeline.pdir(pid) / "transcript.json", {}) or {}
    return [w for w in all_words(tr) if w["end"] >= start and w["start"] <= end]


@app.get("/api/projects/{pid}/track")
def track(pid: str, start: float, end: float, w: dict = Depends(who)):
    """Camera path (face-follow / full-frame per shot) used by the live preview and by renders."""
    m = _own(pid, w)
    d = pipeline.pdir(pid)
    a, b = pipeline.track_range(start, end, m.get("duration") or 0)
    plan = render.get_tracks(m["video_path"], [(a, b)], [], d, pipeline.CACHE, priority=True,
                             profile=pipeline.resolve_profile(m))[0]
    return {"start": a, "end": b, "plan": plan}


@app.post("/api/projects/{pid}/clips/{cid}/fx")
def clip_fx(pid: str, cid: str, settings: dict, w: dict = Depends(who)):
    """Timeline (teaser + jump cuts) and zoom plan for the live preview: same code the renderer uses."""
    m = _own(pid, w)
    d = pipeline.pdir(pid)
    clip = next((c for c in pipeline.get_clips(pid) if c["id"] == cid), None)
    if not clip:
        raise HTTPException(404)
    words_ = all_words(read_json(d / "transcript.json", {}) or {})
    A = read_json(d / "audio.json")
    S = {**render.DEFAULTS, **settings}
    segs, has_teaser = fx.timeline(clip, S, words_, A, m.get("duration"))
    words_out, total = fx.map_words(segs, words_)
    ev = fx.zoom_plan(segs, A, words_out, S["zoom"])
    return {"segments": segs, "teaser": has_teaser, "zooms": ev, "total": round(total, 3),
            "push": fx.ZOOM_STYLES.get(S["zoom"], fx.ZOOM_STYLES["off"])[0]}


@app.post("/api/projects/{pid}/clips/{cid}/settings")
def save_settings(pid: str, cid: str, settings: dict, w: dict = Depends(who)):
    _own(pid, w)
    pipeline.save_clip_settings(pid, cid, settings)
    return {"ok": True}


# ---------------- rendering ----------------
def _slug(s: str) -> str:
    s = re.sub(r"[^\w\s-]", "", s or "").strip().lower()
    return re.sub(r"[\s_-]+", "-", s)[:40] or "clip"


def _do_render(jid: str, pid: str, cid: str, settings: dict):
    t0 = time.time()
    try:
        _job_update(jid, status="running", message="Starting")
        d = pipeline.pdir(pid)
        m = pipeline.get_meta(pid)
        clip = next(c for c in pipeline.get_clips(pid) if c["id"] == cid)
        words_ = all_words(read_json(d / "transcript.json", {}) or {})
        A = read_json(d / "audio.json")
        sc = read_json(d / "scenes.json", [])
        name = f"{clip['rank']:02d}_{_slug(settings.get('hook_text') or clip.get('title'))}_{settings.get('aspect', '9:16').replace(':', 'x')}_{time.strftime('%H%M%S')}.mp4"
        out = d / "renders" / name

        def prog(p, msg=""):
            _job_update(jid, progress=round(p, 3), message=msg)

        res = render.render_clip(m["video_path"], clip, words_, A, sc, d, out,
                                 {**settings, "_profile": pipeline.resolve_profile(m)}, pipeline.CACHE, prog)
        pipeline.save_clip_settings(pid, cid, settings)
        _job_update(jid, status="done", progress=1.0, message="Done", file=name, result=res)
        settings = {**render.DEFAULTS, **settings}
        telemetry.track("clip_rendered", aspect=str(settings.get("aspect", "9:16")), quality=str(settings.get("quality", "")),
                        captions=bool(settings.get("captions", True)), hook=bool(settings.get("hook_on")),
                        zoom=str(settings.get("zoom", "")), seconds=round(time.time() - t0, 1),
                        clip_seconds=round(float(clip.get("end", 0)) - float(clip.get("start", 0)), 1))
    except Exception as e:
        traceback.print_exc()
        _job_update(jid, status="error", message=str(e)[:1500])
        telemetry.track("render_failed")


class RenderReq(BaseModel):
    settings: dict = {}


@app.post("/api/projects/{pid}/clips/{cid}/render")
def render_one(pid: str, cid: str, req: RenderReq, w: dict = Depends(who)):
    _own(pid, w)
    _check_quota(w, "renders")
    return _queue_render(pid, cid, req, w)


def _queue_render(pid: str, cid: str, req: RenderReq, w: dict):
    if w["role"] == "guest" and str(req.settings.get("quality", "")).lower() in ("1440", "2160", "4k"):
        req.settings["quality"] = "1080"
    AUTH.record(w["owner"], w["ip"], "renders")
    jid = uuid.uuid4().hex[:12]
    JOBS[jid] = {"id": jid, "pid": pid, "cid": cid, "status": "queued", "progress": 0, "message": "Queued",
                 "created": time.time(), "owner": w["owner"]}
    render_pool.submit(_do_render, jid, pid, cid, req.settings)
    return JOBS[jid]


class RenderAllReq(BaseModel):
    settings: dict = {}
    top: int = 5


@app.post("/api/projects/{pid}/render_all")
def render_all(pid: str, req: RenderAllReq, w: dict = Depends(who)):
    _own(pid, w)
    picks = pipeline.get_clips(pid)[: max(1, min(req.top, 20))]
    _check_quota(w, "renders", len(picks))
    jobs = []
    for c in picks:
        s = {**req.settings, **{k: v for k, v in (c.get("settings") or {}).items() if k in ("hook_text", "start", "end", "texts")}}
        if "hook_text" not in (c.get("settings") or {}):
            s.pop("hook_text", None)  # each clip keeps its own suggested hook
        jobs.append(_queue_render(pid, c["id"], RenderReq(settings=s), w))
    return jobs


@app.get("/api/jobs")
def jobs(pid: str | None = None, w: dict = Depends(who)):
    with JLOCK:
        js = [{k: v for k, v in j.items() if k != "owner"} for j in JOBS.values()
              if (not pid or j["pid"] == pid) and j.get("owner") == w["owner"]]
    return sorted(js, key=lambda j: j["created"], reverse=True)


def _renders(pid: str):
    rd = pipeline.pdir(pid) / "renders"
    if not rd.exists():
        return []
    out = []
    for f in sorted(rd.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True):
        if f.stat().st_size > 1000:
            out.append({"name": f.name, "size": f.stat().st_size, "mtime": f.stat().st_mtime,
                        "srt": f.with_suffix(".srt").name if f.with_suffix(".srt").exists() else None})
    return out


@app.get("/api/projects/{pid}/renders/{name}")
def get_render(pid: str, name: str, download: int = 0, w: dict = Depends(who)):
    _own(pid, w)
    if "/" in name or "\\" in name or not (name.endswith(".mp4") or name.endswith(".srt")):
        raise HTTPException(400)
    f = pipeline.pdir(pid) / "renders" / name
    if not f.exists():
        raise HTTPException(404)
    mt = "video/mp4" if name.endswith(".mp4") else "application/x-subrip"
    return FileResponse(f, media_type=mt, filename=name if (download or name.endswith(".srt")) else None)


@app.post("/api/projects/{pid}/renders/{name}/reveal")
def reveal(pid: str, name: str, w: dict = Depends(who)):
    _own(pid, w)
    if not LOCAL:
        raise HTTPException(404)
    f = pipeline.pdir(pid) / "renders" / name
    if sys.platform == "win32" and f.exists():
        import subprocess

        subprocess.Popen(["explorer", "/select,", str(f)])
    return {"path": str(f)}


# ---------------- projects left half-done when the app last closed ----------------
def _mark_interrupted():
    for m in pipeline.list_projects():
        if m.get("status") in ("running", "queued"):
            pipeline.update_meta(m["id"], status="error", message="Interrupted",
                                 error="ClipForge closed before this finished. Click Try again to carry on.")


_mark_interrupted()


@app.on_event("startup")
async def _quiet_resets():
    """The video player cancels chunk downloads all the time (seeking, switching clips). On Windows asyncio logs
    each one as 'ConnectionResetError: forcibly closed', which buries real errors in the log: ignore those."""
    import asyncio
    loop = asyncio.get_running_loop()
    default = loop.get_exception_handler()

    def handler(lp, ctx):
        if isinstance(ctx.get("exception"), (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        if default is None:
            lp.default_exception_handler(ctx)
        else:
            default(lp, ctx)
    loop.set_exception_handler(handler)


# ---------------- clean-up of old projects (hosted) ----------------
def _cleanup_loop():
    while True:
        try:
            cfg = pipeline.load_config().get("limits")
            now = time.time()
            for m in pipeline.list_projects():
                o = m.get("owner") or "local"
                role = "guest" if o.startswith("g:") else "user" if o.startswith("u:") else None
                if role is None:
                    continue
                if o.startswith("u:"):
                    u = AUTH.user(int(o[2:]))
                    if u and u["role"] == "admin":
                        continue
                keep = authmod.limits_for(role, cfg)["keep_hours"] * 3600
                if now - m.get("created", now) > keep and m.get("status") in ("ready", "error"):
                    pipeline.delete_project(m["id"])
        except Exception:
            traceback.print_exc()
        time.sleep(3600)


if not LOCAL:
    threading.Thread(target=_cleanup_loop, daemon=True).start()


# ---------------- static UI ----------------
app.mount("/fonts", StaticFiles(directory=str(FONTS_DIR)), name="fonts")
app.mount("/static", StaticFiles(directory=str(ROOT / "web")), name="static")


@app.middleware("http")
async def no_stale_ui(request: Request, call_next):
    resp = await call_next(request)
    if request.url.path.startswith("/static/") or request.url.path == "/":
        resp.headers["Cache-Control"] = "no-cache"   # browser re-checks, so an update shows up on the next refresh
    return resp


@app.get("/", response_class=HTMLResponse)
def index():
    web = ROOT / "web"
    html = (web / "index.html").read_text(encoding="utf-8")
    for f in ("style.css", "app.js"):   # version each file by its modified time
        html = html.replace(f"/static/{f}", f"/static/{f}?v={int((web / f).stat().st_mtime)}")
    return html


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("CLIPFORGE_PORT", "8765"))
    host = os.environ.get("CLIPFORGE_HOST", "127.0.0.1")
    if "--no-browser" not in sys.argv and LOCAL:
        threading.Timer(1.5, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    print(f"ClipForge ({MODE}) running at http://{host}:{port}  (Ctrl+C to stop)")
    uvicorn.run(app, host=host, port=port, log_level="warning", proxy_headers=TRUST_PROXY)
