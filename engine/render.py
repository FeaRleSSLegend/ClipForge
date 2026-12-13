"""Render one short: reframe (face-tracked crop or blurred-fit), zoom punches, optional teaser hook,
progress bar, colour grade, animated captions, hook title and text overlays, loudness-normalised audio."""
from __future__ import annotations

import math
import os
import shutil
import subprocess
import wave
from pathlib import Path

import cv2
import numpy as np

from . import captions as cap
from . import fx
from .grade import filter_chain
from .util import _NO_WINDOW, FONTS_DIR, ffmpeg_bin, popen, probe, read_json, write_json
from .vision import Camera, track_subject

DEFAULTS = {
    "aspect": "9:16",          # 9:16 | 4:5 | 1:1 | 16:9 | 3:4
    "quality": "1080",         # 1080 | 720
    "framing": "smart",        # smart (face tracking) | fit (blurred background) | center
    "captions": True,
    "caption_style": "bold_pop",
    "caption_position": "bottom",
    "caption_size": 1.0,
    "caption_words": None,
    "highlight_color": None,
    "hook_on": False,          # on-screen hook title at the top (optional)
    "hook_text": None,         # None -> clip title
    "hook_style": "white_box",
    "hook_duration": 3.5,      # seconds; 0 = whole clip
    "hook_mode": "natural",    # natural | teaser (flash the best moment first)
    "start": None, "end": None,
    "zoom": "smooth",          # off | subtle | smooth | punchy
    "tighten": False,          # remove pauses and filler words (jump cuts)
    "clean_audio": False,      # reduce background noise / hum
    "two_people": "split",     # split | follow : two people side by side
    "game_view": "crop",       # crop | fit : gameplay without a facecam
    "logo": "",                # file from the brand/ folder
    "logo_pos": "tr", "logo_size": 0.16, "logo_opacity": 0.9,
    "grade": "vibrant",
    "brightness": 0.0, "contrast": 1.0, "saturation": 1.0, "warmth": 0.0, "lut": None,
    "progress_bar": True, "progress_color": "FFE600",
    "sfx": "subtle",           # off | subtle | bold : whooshes on zoom punches and transitions
    "music": "",               # file name from the music/ folder, "" = none
    "music_volume": 0.18,      # 0..1, before ducking under speech
    "texts": [],
    "fps": None,
}


def _out_size(aspect: str, quality: str) -> tuple[int, int]:
    W, H = cap.ASPECTS.get(aspect, cap.ASPECTS["9:16"])
    if str(quality) == "720":
        W, H = int(round(W * 2 / 3 / 2) * 2), int(round(H * 2 / 3 / 2) * 2)
    return W, H


MUSIC_DIR = Path(os.environ.get("CLIPFORGE_MUSIC_DIR") or Path(__file__).resolve().parent.parent / "music")


def list_music() -> list[str]:
    MUSIC_DIR.mkdir(exist_ok=True)
    return sorted(p.name for p in MUSIC_DIR.iterdir() if p.suffix.lower() in (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"))


def _whoosh(sr: int, dur: float = 0.45, seed: int = 0) -> np.ndarray:
    """Synthesized whoosh: noise through a low-pass filter that sweeps up then down, with a swelling envelope."""
    rng = np.random.default_rng(seed)
    n = int(dur * sr)
    x = rng.normal(0, 1, n)
    t = np.linspace(0, 1, n)
    fc = 300 + 5200 * np.sin(np.pi * np.clip(t * 1.15, 0, 1)) ** 2   # cutoff sweep (Hz)
    a = np.exp(-2 * np.pi * fc / sr)
    y = np.empty(n)
    acc = 0.0
    for i in range(n):  # time-varying one-pole low-pass
        acc = (1 - a[i]) * x[i] + a[i] * acc
        y[i] = acc
    env = np.sin(np.pi * np.clip(t, 0, 1)) ** 1.5 * (0.35 + 0.65 * t)    # swells into the hit
    y = y * env
    return y / (np.abs(y).max() + 1e-9)


def _write_audio(src: str, segs, out: str, sr: int = 48000, sfx_times: list[float] | None = None, sfx_level: float = 0.0):
    pieces = []
    for a, b in segs:
        r = subprocess.run([ffmpeg_bin(), "-nostdin", "-v", "error", "-ss", f"{a:.3f}", "-i", src, "-t", f"{b - a:.3f}",
                            "-vn", "-ac", "2", "-ar", str(sr), "-f", "s16le", "-"], capture_output=True, creationflags=_NO_WINDOW)
        x = np.frombuffer(r.stdout, np.int16).reshape(-1, 2).astype(np.float32)
        want = int(round((b - a) * sr))
        if len(x) < want:
            x = np.vstack([x, np.zeros((want - len(x), 2), np.float32)])
        x = x[:want]
        f = min(len(x) // 4, int(0.012 * sr))
        if f > 0:
            ramp = np.linspace(0, 1, f)[:, None]
            x[:f] *= ramp
            x[-f:] *= ramp[::-1]
        pieces.append(x)
    y = np.vstack(pieces) if pieces else np.zeros((sr, 2), np.float32)
    if sfx_times and sfx_level > 0:
        peak = 32767 * sfx_level
        for k, t in enumerate(sfx_times):
            wv = _whoosh(sr, 0.45, seed=k)
            i0 = int(max(0.0, t - 0.32) * sr)  # the whoosh peaks just as the punch / cut lands
            i1 = min(len(y), i0 + len(wv))
            if i1 > i0:
                y[i0:i1] += (wv[: i1 - i0] * peak)[:, None]
    with wave.open(out, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(np.clip(y, -32768, 32767).astype(np.int16).tobytes())


def _decode(src: str, a: float, b: float, fps: float, max_h: int):
    cmd = [ffmpeg_bin(), "-nostdin", "-v", "error", "-ss", f"{a:.3f}", "-i", src, "-t", f"{b - a:.3f}", "-an",
           "-vf", f"fps={fps},scale=-2:'min(ih,{max_h})'", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    return cmd


def render_clip(src: str, clip: dict, words: list[dict], analysis: dict, scene_cuts: list[float],
                project_dir: Path, out_path: Path, settings: dict | None = None, cache_dir: Path | None = None,
                progress=lambda p, m="": None) -> dict:
    S = {**DEFAULTS, **{k: v for k, v in (settings or {}).items() if v is not None or k in ("hook_text",)}}
    info = probe(src)
    sw, sh = info["width"], info["height"]
    fps = float(S["fps"] or min(30.0, round(info["fps"]))) or 30.0
    W, H = _out_size(S["aspect"], S["quality"])
    segs, has_teaser = fx.timeline(clip, S, words, analysis, info["duration"] or None)
    words_out, total = fx.map_words(segs, words)

    # subject tracking (cached)
    progress(0.02, "Tracking subject")
    tracks = (get_tracks(src, segs, scene_cuts, project_dir, cache_dir, priority=True, profile=S.get("_profile") or "general")
              if S["framing"] == "smart" else [[] for _ in segs])

    # build overlays
    rdir = out_path.parent
    rdir.mkdir(parents=True, exist_ok=True)
    fonts_local = rdir / "fonts"
    if not fonts_local.exists():
        shutil.copytree(FONTS_DIR, fonts_local)
    hook_text = S["hook_text"] if S["hook_text"] is not None else clip.get("title", "")
    hook = ({"text": hook_text, "style": S["hook_style"], "duration": S["hook_duration"]}
            if (S.get("hook_on") and hook_text) else None)
    cap_pos = S["caption_position"]
    if cap_pos == "bottom" and S["framing"] == "smart" and W / H < 0.9:
        dur_by = {}
        for plan in tracks:
            for shot_ in (plan or {}).get("shots", []):
                dur_by[shot_["mode"]] = dur_by.get(shot_["mode"], 0) + max(0.1, shot_.get("t1", shot_["t0"]) - shot_["t0"])
        if dur_by and dur_by.get("split", 0) > 0.5 * sum(dur_by.values()) and S.get("two_people") != "follow":
            cap_pos = "middle"   # captions sit on the seam between the two people, not over a face
    ass = cap.build_ass(W, H, words_out, total, S["caption_style"], cap_pos, float(S["caption_size"]),
                        S["caption_words"], hook, S["texts"], bool(S["captions"]), S["highlight_color"])
    stem = out_path.stem
    (rdir / f"{stem}.ass").write_text(ass, encoding="utf-8")

    lut_rel = None
    if S.get("lut"):
        lp = Path(S["lut"])
        if lp.exists():
            shutil.copy(lp, rdir / "lut.cube")
            lut_rel = "lut.cube"
    grade = filter_chain(S["grade"], float(S["brightness"]), float(S["contrast"]), float(S["saturation"]),
                         float(S["warmth"]), lut_rel)
    zev = fx.zoom_plan(segs, analysis, words_out, S["zoom"])
    progress(0.08, "Preparing audio")
    sfx_lv = {"off": 0.0, "subtle": 0.07, "bold": 0.14}.get(S.get("sfx") or "off", 0.0)
    sfx_t = fx.sfx_times(zev, segs, has_teaser)
    (rdir / f"{stem}.srt").write_text(fx.srt(words_out), encoding="utf-8")
    _write_audio(src, segs, str(rdir / f"{stem}.wav"), sfx_times=sfx_t, sfx_level=sfx_lv)
    music = (MUSIC_DIR / S["music"]) if S.get("music") else None
    if music is not None and not music.exists():
        music = None
    vf = ",".join(x for x in [grade, f"subtitles=f={stem}.ass:fontsdir=fonts"] if x)
    preset = "veryfast" if str(S["quality"]) == "720" else "medium"
    loud = "loudnorm=I=-14:TP=-1.5:LRA=11"
    clean = "highpass=f=80,afftdn=nf=-25:tn=1," if S.get("clean_audio") else ""
    if music is not None:
        mv = max(0.0, min(1.0, float(S.get("music_volume") or 0.18)))
        fc = (f"[0:v]{vf}[v];[1:a]{clean}asplit=2[sp][key];"
              f"[2:a]aformat=channel_layouts=stereo,aresample=48000,volume={mv:.3f},"
              f"afade=t=in:d=1,afade=t=out:st={max(0.0, total - 1.5):.2f}:d=1.5[mu];"
              f"[mu][key]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=450[duck];"
              f"[sp][duck]amix=inputs=2:duration=first:normalize=0,{loud}[a]")
        ins = ["-i", f"{stem}.wav", "-stream_loop", "-1", "-i", str(music)]
    else:
        fc = f"[0:v]{vf}[v];[1:a]{clean}{loud}[a]"
        ins = ["-i", f"{stem}.wav"]
    enc_cmd = [ffmpeg_bin(), "-nostdin", "-v", "error", "-y",
               "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", f"{fps}", "-i", "-",
               *ins, "-filter_complex", fc, "-map", "[v]", "-map", "[a]",
               "-c:v", "libx264", "-preset", preset, "-crf", "20", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart",
               "-t", f"{total:.3f}", out_path.name]
    enc = popen(enc_cmd, cwd=str(rdir), stdin=subprocess.PIPE, stderr=subprocess.PIPE)

    cams = [Camera(t) for t in tracks]
    zf = lambda t: fx.zoom_at(t, zev, segs, S["zoom"])  # noqa: E731
    aspect = W / H
    max_dec_h = 1080 if str(S["quality"]) != "720" else 1080
    logo = _load_logo(S, W, H)
    bar_col = tuple(int(S["progress_color"].lstrip("#")[i:i + 2], 16) for i in (4, 2, 0))
    n_total = int(total * fps)
    k = 0
    off = 0.0
    try:
        for si, (a, b) in enumerate(segs):
            dec = popen(_decode(src, a, b, fps, max_dec_h), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            # decoded size
            dh = min(sh, max_dec_h)
            dw = int(round(sw * dh / sh / 2) * 2)
            fsize = dw * dh * 3
            n_seg = int(round((b - a) * fps))
            dw_ratio = dw / dh
            cam = cams[si]
            shot_k = cam.shot_at(a)
            ref_h = None      # histogram at the start of the pending transition window
            trans = None      # (previous shot index, output time it started) while crossfading crop <-> fit
            last = None
            for i in range(n_seg):
                buf = dec.stdout.read(fsize)
                if len(buf) == fsize:
                    fr = np.frombuffer(buf, np.uint8).reshape(dh, dw, 3)
                    last = fr
                elif last is not None:
                    fr = last
                else:
                    fr = np.zeros((dh, dw, 3), np.uint8)
                t_out = off + i / fps
                t_src = a + i / fps
                z = zf(t_out)
                if S["framing"] == "smart":
                    # switch on the exact frame the picture starts changing (cut or the start of a crossfade)
                    if shot_k + 1 < len(cam.shots):
                        nx = cam.shots[shot_k + 1]
                        go = t_src >= nx["t0"] + (0.45 if nx["mode"] == "crop" else 0.0)
                        if t_src >= nx["tp"] - 0.5 / fps:
                            g = cv2.cvtColor(cv2.resize(fr, (64, 36), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
                            h = cv2.calcHist([g], [0], None, [32], [0, 256]).ravel()
                            h /= h.sum() + 1e-6
                            if ref_h is None:
                                ref_h, last_h, changing = h, h, False
                            moved = 0.5 * float(np.abs(h - ref_h).sum())
                            step = 0.5 * float(np.abs(h - last_h).sum())
                            last_h = h
                            if nx["mode"] != "fit" and cam.shots[shot_k]["mode"] == "fit":
                                # leaving a slide: wait until the crossfade has finished (picture settled)
                                if moved > 0.1:
                                    changing = True
                                if changing and step < 0.04:
                                    go = True
                            elif moved > 0.1:
                                go = True  # cut, or the first frame of a crossfade: switch now
                        if go:
                            if cam.shots[shot_k]["mode"] != nx["mode"]:
                                trans = (shot_k, t_out)
                            shot_k += 1
                            ref_h = None
                    view = apply_overrides(cam.view(shot_k, t_src), S)
                    out = _layout(fr, view, W, H, z, dw_ratio)
                    if trans is not None:
                        f = (t_out - trans[1]) / 0.2
                        if f >= 1:
                            trans = None
                        else:
                            prev = _layout(fr, apply_overrides(cam.view(trans[0], t_src), S), W, H, z, dw_ratio)
                            e = 1 - (1 - f) ** 2  # ease-out: most of the move happens immediately
                            out = cv2.addWeighted(prev, 1 - e, out, e, 0)
                else:
                    if S["framing"] == "fit":
                        cx, cy, mode = 0.5, 0.5, "fit"
                    else:
                        cx, cy, mode = 0.5, 0.45, "crop"
                    out = _frame_for(fr, mode, W, H, aspect, cx, cy, z, dw_ratio)
                if has_teaser and si == 1 and i < 4:  # flash at the teaser -> main cut
                    alpha = [0.7, 0.45, 0.25, 0.1][i]
                    out = cv2.addWeighted(out, 1 - alpha, np.full_like(out, 255), alpha, 0)
                if logo is not None:
                    _blend_logo(out, *logo)
                if S["progress_bar"]:
                    bh = max(6, int(H * 0.007))
                    cv2.rectangle(out, (0, H - bh), (int(W * min(1, (k + 1) / max(1, n_total))), H), bar_col, -1)
                enc.stdin.write(out.tobytes())
                k += 1
                if k % 15 == 0:
                    progress(0.1 + 0.88 * k / max(1, n_total), f"Rendering {int(100 * k / max(1, n_total))}%")
            dec.stdout.close()
            dec.kill()
            dec.wait()
            off += b - a
        enc.stdin.close()
        err = enc.stderr.read().decode("utf-8", "replace")
        enc.wait()
    except BrokenPipeError:
        err = enc.stderr.read().decode("utf-8", "replace")
        enc.wait()
        raise RuntimeError("Encoder stopped: " + err[-1500:])
    if enc.returncode != 0:
        raise RuntimeError("Encoder failed: " + err[-1500:])
    for f in (rdir / f"{stem}.wav",):
        try:
            f.unlink()
        except Exception:
            pass
    progress(1.0, "Done")
    return {"path": str(out_path), "duration": round(total, 2), "width": W, "height": H, "zoom_events": zev,
            "segments": segs}


_TRACK_LOCKS: dict = {}
_PRIORITY: dict = {}  # project -> number of interactive requests waiting (background work yields to them)


def priority_waiting(project_dir: Path) -> bool:
    return _PRIORITY.get(str(project_dir), 0) > 0


def get_tracks(src, segs, scene_cuts, project_dir: Path, cache_dir: Path | None = None,
               priority: bool = False, profile: str = "general") -> list[dict]:
    """Camera plans for each (start, end) source range. Reuses any cached plan that covers the range."""
    import threading

    key = str(project_dir)
    hit = _cached_plans(segs, project_dir, profile)   # already worked out: answer at once, no waiting
    if hit is not None:
        return hit
    lock = _TRACK_LOCKS.setdefault(key, threading.Lock())
    if priority:
        _PRIORITY[key] = _PRIORITY.get(key, 0) + 1
    try:
        with lock:
            return _get_tracks_locked(src, segs, scene_cuts, project_dir, cache_dir, profile)
    finally:
        if priority:
            _PRIORITY[key] -= 1


def _cached_plans(segs, project_dir: Path, profile: str) -> list[dict] | None:
    """Saved camera plans covering every range, or None if any range still needs working out."""
    import re as _re

    from .vision import TRACK_VERSION
    pk = "g" if profile == "gaming" else "c"
    tdir = project_dir / "tracks"
    if not tdir.exists():
        return None
    cached = []
    for f in tdir.glob(f"v{TRACK_VERSION}{pk}_*.json"):
        m = _re.match(rf"v{TRACK_VERSION}{pk}_([\d.]+)_([\d.]+)\.json$", f.name)
        if m:
            cached.append((float(m.group(1)), float(m.group(2)), f))
    cached.sort(key=lambda c: c[1] - c[0])
    out = []
    for (a, b) in segs:
        hit = next((f for (ca, cb, f) in cached if ca <= a + 0.05 and cb >= b - 0.05), None)
        p = read_json(hit) if hit else None
        if p is None:
            return None
        out.append(p)
    return out


def _get_tracks_locked(src, segs, scene_cuts, project_dir: Path, cache_dir: Path | None = None,
                       profile: str = "general") -> list[dict]:
    pk = "g" if profile == "gaming" else "c"   # gaming plans differ (facecam / steady crop)
    import re as _re

    from .vision import TRACK_VERSION

    if True:
        tdir = project_dir / "tracks"
        tdir.mkdir(exist_ok=True)
        cached = []
        for f in tdir.glob(f"v{TRACK_VERSION}{pk}_*.json"):
            m = _re.match(rf"v{TRACK_VERSION}{pk}_([\d.]+)_([\d.]+)\.json$", f.name)
            if m:
                cached.append((float(m.group(1)), float(m.group(2)), f))
        plans, need = [], []
        for (a, b) in segs:
            hit = next((f for (ca, cb, f) in sorted(cached, key=lambda c: c[1] - c[0])
                        if ca <= a + 0.05 and cb >= b - 0.05), None)
            p = read_json(hit) if hit else None
            if p is None:
                need.append((a, b))
            plans.append(p)
        if need:
            words = None
            try:
                from .transcribe import all_words
                words = all_words(read_json(project_dir / "transcript.json", {}) or {})
            except Exception:
                pass
            res, kind = track_subject(src, need, scene_cuts, cache_dir or project_dir, profile=profile, words=words)
            it = iter(res)
            for i, (a, b) in enumerate(segs):
                if plans[i] is None:
                    plans[i] = next(it)
                    write_json(tdir / f"v{TRACK_VERSION}{pk}_{a:.2f}_{b:.2f}.json", plans[i])
        return plans


BRAND_DIR = Path(os.environ.get("CLIPFORGE_BRAND_DIR") or Path(__file__).resolve().parent.parent / "brand")


def list_logos() -> list[str]:
    BRAND_DIR.mkdir(exist_ok=True)
    return sorted(p.name for p in BRAND_DIR.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))


def _load_logo(S, W, H):
    if not S.get("logo"):
        return None
    p = BRAND_DIR / S["logo"]
    img = cv2.imread(str(p), cv2.IMREAD_UNCHANGED) if p.exists() else None
    if img is None:
        return None
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
    if img.shape[2] == 3:
        img = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
    lw = max(16, int(min(W, H) * float(S.get("logo_size") or 0.16)))
    lh = max(8, int(img.shape[0] * lw / img.shape[1]))
    img = cv2.resize(img, (lw, lh), interpolation=cv2.INTER_AREA)
    m = int(min(W, H) * 0.04)
    pos = S.get("logo_pos") or "tr"
    x = m if pos in ("tl", "bl") else W - lw - m
    y = int(H * 0.06) if pos in ("tl", "tr") else H - lh - int(H * 0.08)
    a = (img[:, :, 3:4].astype(np.float32) / 255.0) * float(S.get("logo_opacity") or 0.9)
    return img[:, :, :3].astype(np.float32), a, x, y


def _blend_logo(out, rgb, a, x, y):
    h, w = rgb.shape[:2]
    roi = out[y:y + h, x:x + w].astype(np.float32)
    out[y:y + h, x:x + w] = (roi * (1 - a) + rgb * a).astype(np.uint8)


def _box(fr, W, H, cx, cy, hfrac=1.0, z=1.0, top_bias=0.42):
    """Crop a W:H window (height = hfrac of the source, / zoom) around (cx, cy), sub-pixel, scaled to W x H."""
    dh, dw = fr.shape[:2]
    aspect = W / H
    ch = dh * min(1.0, hfrac) / z
    cw = ch * aspect
    if cw > dw / z:
        cw = dw / z
        ch = cw / aspect
    x0 = min(max(0.0, cx * dw - cw / 2), dw - cw)
    y0 = min(max(0.0, cy * dh - ch * top_bias), dh - ch)
    s = W / cw
    M = np.float32([[s, 0, -x0 * s], [0, s, -y0 * s]])
    return cv2.warpAffine(fr, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def _speaker(v: dict) -> tuple[float, float, float]:
    """(cx, cy, face height) of whoever is talking right now."""
    if v.get("act") == 1 and "cx2" in v:
        return v["cx2"], v.get("cy2", 0.45), v.get("fh2", 0.2)
    return v["cx"], v.get("cy", 0.45), v.get("fh", 0.2)


def apply_overrides(v: dict, S: dict) -> dict:
    if v.get("mode") == "split" and S.get("two_people") == "follow":
        cx, cy, fh = _speaker(v)  # cut to the active speaker, like a multi-camera edit
        return {**v, "mode": "crop", "cx": cx, "cy": cy}
    if v.get("mode") == "game" and S.get("game_view") == "fit":
        return {**v, "mode": "fit"}
    return v


def _layout(fr, v: dict, W: int, H: int, z: float, src_ratio: float) -> np.ndarray:
    """Draw one output frame for a camera view (see vision._plan for the layouts)."""
    mode = v.get("mode", "crop")
    vertical = W / H < 0.9
    if mode in ("split", "stack", "react") and not vertical:
        mode = "crop" if mode == "split" else "fit"   # wide outputs keep the whole scene
        v = {**v, "cx": 0.5}
    if mode == "screen" and not vertical:
        mode = "fit"
    if mode == "screen":
        # webcam on top, the content it sits beside (chess board, code, slides) filling the rest
        x, y, w, h = v["cam"]
        x, y, w, h = x + 0.012, y + 0.02, w - 0.024, h - 0.04      # stay inside the overlay's border
        dh, dw = fr.shape[:2]
        th = int(round(H * min(0.4, max(0.25, (W / ((w * dw) / (h * dh))) / H))))
        pa = W / th
        need_h = h if (h * dh) * pa >= w * dw else (w * dw / pa) / dh
        top = _box(fr, W, th, x + w / 2, y + h / 2, need_h, 1.0, 0.5)
        cx0, cy0, cw0, ch0 = v["content"]
        xa, ya = int(cx0 * dw), int(cy0 * dh)
        xb, yb = max(xa + 2, int((cx0 + cw0) * dw)), max(ya + 2, int((cy0 + ch0) * dh))
        bot = _fit_frame(fr[ya:yb, xa:xb], W, H - th, z, top=True)   # free space below = room for captions
        out = np.vstack([top, bot])
        cv2.rectangle(out, (0, th - 2), (W, th + 2), (12, 12, 14), -1)
        return out
    if mode == "react":
        # the clip being watched on top (it's often already vertical), the talking host below
        x, y, w, h = v["rect"]
        dh, dw = fr.shape[:2]
        th = int(round(H * 0.58))
        x0, y0 = int(x * dw), int(y * dh)
        x1, y1 = max(x0 + 2, int((x + w) * dw)), max(y0 + 2, int((y + h) * dh))
        panel = _fit_frame(fr[y0:y1, x0:x1], W, th, 1.0)
        cx, cy, fh = _speaker(v)
        bot = _box(fr, W, H - th, cx, cy, float(np.clip(fh * 2.3, 0.3, 1.0)), z)
        out = np.vstack([panel, bot])
        cv2.rectangle(out, (0, th - 2), (W, th + 2), (12, 12, 14), -1)
        return out
    if mode == "split":
        hp = H // 2
        top = _box(fr, W, hp, v["cx"], v["cy"], float(np.clip(v.get("fh", 0.2) * 3.4, 0.4, 1.0)), z)
        bot = _box(fr, W, H - hp, v["cx2"], v["cy2"], float(np.clip(v.get("fh2", 0.2) * 3.4, 0.4, 1.0)), z)
        out = np.vstack([top, bot])
        cv2.rectangle(out, (0, hp - 2), (W, hp + 2), (12, 12, 14), -1)
        return out
    if mode == "stack":
        x, y, w, h = v["cam"]
        x, y, w, h = x + 0.012, y + 0.02, w - 0.024, h - 0.04      # stay inside the overlay's border
        dh, dw = fr.shape[:2]
        th = int(round(H * min(0.4, max(0.25, (W / ((w * dw) / (h * dh))) / H))))
        pa = W / th
        need_h = h if (h * dh) * pa >= w * dw else (w * dw / pa) / dh
        top = _box(fr, W, th, x + w / 2, y + h / 2, need_h, 1.0, 0.5)
        bot = _box(fr, W, H - th, 0.5, 0.5, 1.0, z, 0.5)
        out = np.vstack([top, bot])
        cv2.rectangle(out, (0, th - 2), (W, th + 2), (12, 12, 14), -1)
        return out
    if mode == "game":
        return _box(fr, W, H, 0.5, 0.5, 1.0, z, 0.5)
    if mode == "fit" and abs(W / H - src_ratio) > 0.05:
        return _fit_frame(fr, W, H, z)
    return _crop_frame(fr, W, H, W / H, v["cx"], v.get("cy", 0.45), z)


def _frame_for(fr, mode, W, H, aspect, cx, cy, z, src_ratio):
    if mode == "fit" and abs(aspect - src_ratio) > 0.05:
        return _fit_frame(fr, W, H, z)
    return _crop_frame(fr, W, H, aspect, cx, cy, z)


def _crop_frame(fr, W, H, aspect, cx, cy, z):
    """Sub-pixel crop + scale in one warp, so slow camera moves glide instead of stepping pixel by pixel."""
    dh, dw = fr.shape[:2]
    ch = dh / z
    cw = ch * aspect
    if cw > dw / z:
        cw = dw / z
        ch = cw / aspect
    x0 = min(max(0.0, cx * dw - cw / 2), dw - cw)
    y0 = min(max(0.0, cy * dh - ch * 0.42), dh - ch)
    s = W / cw
    M = np.float32([[s, 0, -x0 * s], [0, s, -y0 * s]])
    return cv2.warpAffine(fr, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def _fit_frame(fr, W, H, z, top: bool = False):
    dh, dw = fr.shape[:2]
    # background: cover + blur + darken, done at quarter size
    sc = max(W / dw, H / dh)
    small = cv2.resize(fr, (max(2, int(dw * sc / 4)), max(2, int(dh * sc / 4))), interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (0, 0), 6)
    bg = cv2.resize(small, (int(dw * sc), int(dh * sc)), interpolation=cv2.INTER_LINEAR)
    y0, x0 = (bg.shape[0] - H) // 2, (bg.shape[1] - W) // 2
    bg = bg[y0:y0 + H, x0:x0 + W]
    bg = cv2.convertScaleAbs(bg, alpha=0.55, beta=0)
    # foreground: fit inside, scaled by zoom
    fs = min(W / dw, H / dh) * z
    fw, fh = int(dw * fs), int(dh * fs)
    fg = cv2.resize(fr, (fw, fh), interpolation=cv2.INTER_AREA if fs < 1 else cv2.INTER_LINEAR)
    x, y = (W - fw) // 2, (0 if top and fh <= H else (H - fh) // 2)
    sx, sy = max(0, -x), max(0, -y)
    dx, dy = max(0, x), max(0, y)
    w_ = min(fw - sx, W - dx)
    h_ = min(fh - sy, H - dy)
    out = bg.copy()
    out[dy:dy + h_, dx:dx + w_] = fg[sy:sy + h_, sx:sx + w_]
    return out
