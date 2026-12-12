"""Projects on disk + the analysis pipeline (download -> transcribe -> listen -> scenes -> moments)."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import threading
import time
import traceback
from pathlib import Path

from . import audio, ingest, llm, moments, vision
from .transcribe import all_words, transcribe
from .util import fmt_time, probe, read_json, write_json

APP_DIR = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("CLIPFORGE_HOME", APP_DIR / "workspace"))
PROJECTS = HOME / "projects"
CACHE = HOME / "models"
CONFIG = HOME / "config.json"

DEFAULT_CONFIG = {
    "whisper_model": "small",      # tiny | base | small | medium | large-v3
    "language": None,              # None = auto
    "min_len": 15, "max_len": 60, "max_clips": 20,
    "use_yamnet": True,
    "cookies_browser": "",
    "llm": {"provider": "none", "model": "", "ollama_host": "http://127.0.0.1:11434", "anthropic_key": "", "openai_key": ""},
    "default_render": {},
}

_lock = threading.Lock()


def load_config() -> dict:
    cfg = read_json(CONFIG, {}) or {}
    out = {**DEFAULT_CONFIG, **cfg}
    out["llm"] = {**DEFAULT_CONFIG["llm"], **(cfg.get("llm") or {})}
    return out


def save_config(cfg: dict):
    HOME.mkdir(parents=True, exist_ok=True)
    cur = load_config()
    for k, v in cfg.items():
        if k == "llm" and isinstance(v, dict):
            cur["llm"].update(v)
        else:
            cur[k] = v
    write_json(CONFIG, cur)
    return cur


def _pid(source: str) -> str:
    return hashlib.sha1((source + str(time.time())).encode()).hexdigest()[:10]


def pdir(pid: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{6,20}", pid):
        raise ValueError("bad project id")
    return PROJECTS / pid


def create_project(source: str, opts: dict | None = None) -> dict:
    PROJECTS.mkdir(parents=True, exist_ok=True)
    pid = _pid(source)
    d = pdir(pid)
    d.mkdir(parents=True)
    meta = {"id": pid, "source": source, "title": Path(source).stem if not ingest.is_url(source) else source,
            "status": "queued", "stage": "queued", "progress": 0.0, "message": "Waiting to start", "error": None,
            "created": time.time(), "opts": opts or {}}
    write_json(d / "meta.json", meta)
    return meta


def get_meta(pid: str) -> dict | None:
    return read_json(pdir(pid) / "meta.json")


def update_meta(pid: str, **kw):
    with _lock:
        d = pdir(pid)
        m = read_json(d / "meta.json", {}) or {}
        m.update(kw)
        write_json(d / "meta.json", m)
        return m


def list_projects(visible=None) -> list[dict]:
    """visible(meta) -> bool decides which projects this person can see."""
    if not PROJECTS.exists():
        return []
    out = []
    for d in PROJECTS.iterdir():
        m = read_json(d / "meta.json")
        if m and (visible is None or visible(m)):
            c = read_json(d / "clips.json", [])
            m["n_clips"] = len(c or [])
            m["top_score"] = max([x["score"] for x in c], default=None) if c else None
            out.append(m)
    out.sort(key=lambda m: m.get("created", 0), reverse=True)
    return out


def delete_project(pid: str):
    shutil.rmtree(pdir(pid), ignore_errors=True)


# stage weights for one overall progress bar
STAGES = [("download", 0.08), ("transcribe", 0.55), ("audio", 0.15), ("scenes", 0.12), ("moments", 0.10)]


def _progress_fn(pid, stage):
    base = sum(w for s, w in STAGES[: [s for s, _ in STAGES].index(stage)])
    weight = dict(STAGES)[stage]
    last = [0.0]

    def f(p, msg=""):
        now = time.time()
        if now - last[0] < 0.4 and p < 1:
            return
        last[0] = now
        update_meta(pid, stage=stage, progress=round(base + weight * max(0, min(1, p)), 4), message=msg or stage)

    return f


GAME_WORDS = re.compile(r"\b(gameplay|gaming|game|ranked|fortnite|minecraft|valorant|warzone|call of duty|cod|apex|"
                        r"marvel rivals|overwatch|league of legends|lol|dota|fifa|fc ?2\d|gta|roblox|elden ring|"
                        r"speedrun|let'?s play|walkthrough|pvp|clutch|ace|victory royale|stream highlights?)\b", re.I)
SERMON_WORDS = re.compile(r"\b(sermon|service|church|pastor|pst\.?|bishop|apostle|prophet|ministry|worship|"
                          r"communion|bible|sunday|revival|crusade|devotion(al)?|gospel)\b", re.I)
PODCAST_WORDS = re.compile(r"\b(podcast|interview|episode|ep\.? ?\d+|reacts?|reaction|talk show|conversation)\b", re.I)


def resolve_profile(meta: dict) -> str:
    """Content type: what the user picked, or a guess from the title."""
    p = ((meta or {}).get("opts") or {}).get("profile") or "auto"
    if p != "auto":
        return p
    title = (meta or {}).get("title") or ""
    if SERMON_WORDS.search(title):
        return "sermon"
    if GAME_WORDS.search(title):
        return "gaming"
    if PODCAST_WORDS.search(title):
        return "podcast"
    return "general"


def track_range(start: float, end: float, duration: float) -> tuple[float, float]:
    """The padded source range a clip's camera plan covers (shared by preview, renders and precompute)."""
    return max(0.0, round(start - 3, 2)), round(min(duration or end + 3, end + 3), 2)


def precompute_framing(pid: str):
    """Plan the camera for every clip in the background, so the preview is ready when you open a clip."""
    from . import render

    try:
        m = get_meta(pid)
        d = pdir(pid)
        for c in get_clips(pid):
            while render.priority_waiting(d):  # a clip you just opened goes first
                time.sleep(0.2)
            a, b = track_range(c["start"], c["end"], m.get("duration") or 0)
            render.get_tracks(m["video_path"], [(a, b)], [], d, CACHE, profile=resolve_profile(m))
    except Exception:
        traceback.print_exc()


def analyze(pid: str):
    d = pdir(pid)
    meta = get_meta(pid)
    cfg = load_config()
    opts = {**{k: cfg[k] for k in ("whisper_model", "language", "min_len", "max_len", "max_clips", "use_yamnet")},
            **(meta.get("opts") or {})}
    timings = dict(meta.get("timings") or {})
    clock = [time.time()]

    def lap(name):
        now = time.time()
        timings[name] = round(timings.get(name, 0) + now - clock[0], 1)
        clock[0] = now
        update_meta(pid, timings=timings)

    video_thread = None
    video_err = []
    try:
        update_meta(pid, status="running", error=None)
        cookies = cfg.get("cookies_browser") or None
        # 1. media: for links, grab the (small) audio first and fetch the video in the background
        video = meta.get("video_path")
        audio_src = video if video and os.path.exists(video) else None
        if not audio_src:
            if ingest.is_url(meta["source"]):
                audio_src = meta.get("audio_path") if meta.get("audio_path") and os.path.exists(meta.get("audio_path")) else None
                if not audio_src:
                    audio_src, info = ingest.fetch_audio(meta["source"], d, _progress_fn(pid, "download"), cookies)
                    update_meta(pid, audio_path=audio_src, title=info.get("title") or meta["title"], source_meta=info)

                def bg_video():
                    try:
                        last = [0.0]

                        def vp(p, msg=""):
                            if time.time() - last[0] > 1:
                                last[0] = time.time()
                                update_meta(pid, video_progress=round(p, 3))

                        v, inf = ingest.fetch(meta["source"], d, vp, cookies_browser=cookies)
                        update_meta(pid, video_path=v, video_progress=1.0)
                    except Exception as e:
                        video_err.append(str(e))

                video_thread = threading.Thread(target=bg_video, daemon=True)
                video_thread.start()
            else:
                video, info = ingest.fetch(meta["source"], d, _progress_fn(pid, "download"))
                update_meta(pid, video_path=video, title=info.get("title") or meta["title"], source_meta=info)
                audio_src = video
        lap("download_audio" if video_thread else "media")
        pr = probe(audio_src)
        dur = pr["duration"]
        if dur <= 0:
            raise RuntimeError("Could not read the media duration (unsupported or corrupt file).")
        update_meta(pid, duration=dur)
        mx = meta.get("max_minutes")
        if mx and dur > mx * 60 + 5:
            raise RuntimeError(f"This video is {int(dur // 60)} min long. Your limit is {int(mx)} min per video"
                               + (" - create a free account for longer videos." if str(meta.get("owner", "")).startswith("g:") else "."))
        # 2. transcript (cached)
        tr = read_json(d / "transcript.json")
        if not tr:
            if pr["has_audio"]:
                tr = transcribe(audio_src, opts["whisper_model"], opts.get("language"), _progress_fn(pid, "transcribe"))
            else:
                tr = {"language": None, "duration": dur, "segments": [], "engine": "none"}
            write_json(d / "transcript.json", tr)
            lap("transcribe")
        words = all_words(tr)
        # 3. audio signals (cached)
        A = read_json(d / "audio.json")
        if not A:
            A = audio.analyze(audio_src, words, CACHE, dur, bool(opts.get("use_yamnet", True)), _progress_fn(pid, "audio"))
            write_json(d / "audio.json", A)
            lap("audio")
        if read_json(d / "scenes.json") is None:
            write_json(d / "scenes.json", [])  # cuts are now found per clip during framing (much faster)
        # 4. wait for the video if it is still downloading
        if video_thread is not None:
            pf = _progress_fn(pid, "scenes")
            while video_thread.is_alive():
                vp = (get_meta(pid) or {}).get("video_progress") or 0
                pf(vp, f"Finishing the video download ({int(vp * 100)}%)")
                video_thread.join(1.0)
            if video_err:
                raise RuntimeError("Video download failed: " + video_err[0])
            lap("wait_video")
        meta = get_meta(pid)
        pv = probe(meta["video_path"])
        update_meta(pid, width=pv["width"], height=pv["height"], fps=pv["fps"])
        # 5. moments
        find_and_save(pid, opts)
        lap("moments")
        update_meta(pid, status="ready", stage="done", progress=1.0, message="Clips ready")
        threading.Thread(target=precompute_framing, args=(pid,), daemon=True).start()
        _stat("video_analysed", pid, timings)
    except Exception as e:
        traceback.print_exc()
        update_meta(pid, status="error", error=str(e)[:1500], message="Failed")
        _stat("analysis_failed", pid, timings, error=e)


def _stat(event: str, pid: str, timings: dict, error: Exception | None = None):
    """Anonymous numbers only (see engine/telemetry.py); does nothing unless the person opted in."""
    try:
        from . import telemetry
        m = get_meta(pid) or {}
        src = str(m.get("source", ""))
        props = {"video_minutes": round((m.get("duration") or 0) / 60, 1),
                 "source": "link" if src.startswith("http") else "upload" if "upload_" in str(m.get("video_path", "")) else "file",
                 "content_type": resolve_profile(m) if m else "general",
                 "seconds": round(sum(v for v in timings.values() if isinstance(v, (int, float))), 1),
                 "clips": len(get_clips(pid)) if error is None else 0}
        for k in ("download_audio", "transcribe", "audio", "moments"):
            if k in timings:
                props[k + "_s"] = timings[k]
        if error is not None:
            msg = str(error).lower()
            props["stage"] = str(m.get("stage", ""))[:20]
            props["reason"] = ("limit" if "limit" in msg else "youtube_blocked" if "bot" in msg or "blocked" in msg
                               else "download" if "download" in msg else "other")
        telemetry.track(event, **props)
    except Exception:
        pass


def find_and_save(pid: str, opts: dict | None = None) -> list[dict]:
    d = pdir(pid)
    meta = get_meta(pid)
    cfg = load_config()
    o = {**{k: cfg[k] for k in ("min_len", "max_len", "max_clips")}, **(meta.get("opts") or {}), **(opts or {})}
    pf = _progress_fn(pid, "moments")
    pf(0.1, "Scoring moments")
    words = all_words(read_json(d / "transcript.json"))
    A = read_json(d / "audio.json")
    sc = read_json(d / "scenes.json", [])
    clips = moments.find_moments(words, A, meta["duration"], meta.get("source_meta"), sc,
                                 float(o["min_len"]), float(o["max_len"]), int(o["max_clips"]), resolve_profile({**meta, "opts": o}),
                                 o.get("focus", ""))
    if cfg["llm"].get("provider", "none") != "none":
        pf(0.4, "Asking the AI editor for a second opinion")
        clips, err = llm.rerank(clips, cfg["llm"], meta.get("title", ""))
        update_meta(pid, llm_error=err)
    update_meta(pid, profile=resolve_profile({**meta, "opts": o}))
    pf(0.7, "Making thumbnails")
    tdir = d / "thumbs"
    tdir.mkdir(exist_ok=True)
    for c in clips:
        c["start_label"] = fmt_time(c["start"])
        vision.thumbnail(meta["video_path"], c["start"] + min(2.0, c["duration"] / 3), str(tdir / f"{c['id']}.jpg"))
    write_json(d / "clips.json", clips)
    pf(1.0, f"{len(clips)} clips found")
    return clips


def get_clips(pid: str) -> list[dict]:
    return read_json(pdir(pid) / "clips.json", []) or []


def save_clip_settings(pid: str, cid: str, settings: dict):
    with _lock:
        clips = get_clips(pid)
        for c in clips:
            if c["id"] == cid:
                c["settings"] = settings
        write_json(pdir(pid) / "clips.json", clips)
