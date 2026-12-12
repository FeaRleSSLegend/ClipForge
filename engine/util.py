"""Shared helpers: ffmpeg discovery, probing, audio loading, small math."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

ENGINE_DIR = Path(__file__).resolve().parent
FONTS_DIR = ENGINE_DIR / "fonts"

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW on Windows


def _find(name: str) -> str | None:
    p = shutil.which(name)
    if p:
        return p
    # common Windows install spots (winget / scoop / choco / manual)
    if sys.platform == "win32":
        home = Path.home()
        cands = [
            home / "scoop" / "shims" / f"{name}.exe",
            Path(os.environ.get("ProgramData", "C:/ProgramData")) / "chocolatey" / "bin" / f"{name}.exe",
            Path("C:/ffmpeg/bin") / f"{name}.exe",
        ]
        winget = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
        if winget.exists():
            cands += list(winget.glob(f"*FFmpeg*/**/bin/{name}.exe"))
        for c in cands:
            if c.exists():
                return str(c)
    return None


def ffmpeg_bin() -> str:
    p = _find("ffmpeg")
    if not p:
        try:
            import imageio_ffmpeg  # bundled fallback

            p = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            pass
    if not p:
        raise RuntimeError("ffmpeg not found. Run setup.bat (or install ffmpeg and add it to PATH).")
    return p


def ffprobe_bin() -> str | None:
    return _find("ffprobe")


def run(cmd: list[str], cwd: str | None = None, check: bool = True, capture: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, cwd=cwd, capture_output=capture, creationflags=_NO_WINDOW)
    if check and r.returncode != 0:
        err = (r.stderr or b"").decode("utf-8", "replace")[-2000:]
        raise RuntimeError(f"Command failed ({Path(cmd[0]).name}): {err}")
    return r


def popen(cmd: list[str], **kw) -> subprocess.Popen:
    return subprocess.Popen(cmd, creationflags=_NO_WINDOW, **kw)


def probe(path: str) -> dict:
    """Return duration, width, height, fps, has_audio."""
    fp = ffprobe_bin()
    info = {"duration": 0.0, "width": 0, "height": 0, "fps": 30.0, "has_audio": False, "rotation": 0}
    if fp:
        r = run([fp, "-v", "error", "-show_streams", "-show_format", "-of", "json", path])
        d = json.loads(r.stdout)
        info["duration"] = float(d.get("format", {}).get("duration", 0) or 0)
        for s in d.get("streams", []):
            if s.get("codec_type") == "video" and not info["width"] and s.get("disposition", {}).get("attached_pic", 0) == 0:
                info["width"], info["height"] = int(s["width"]), int(s["height"])
                num, _, den = (s.get("avg_frame_rate") or s.get("r_frame_rate") or "30/1").partition("/")
                try:
                    f = float(num) / float(den or 1)
                    info["fps"] = f if 1 < f < 240 else 30.0
                except Exception:
                    pass
                rot = 0
                for sd in s.get("side_data_list", []) or []:
                    if "rotation" in sd:
                        rot = int(sd["rotation"])
                rot = rot or int((s.get("tags") or {}).get("rotate", 0) or 0)
                if abs(rot) % 180 == 90:  # ffmpeg auto-rotates on decode
                    info["width"], info["height"] = info["height"], info["width"]
                info["rotation"] = rot
                if not info["duration"]:
                    info["duration"] = float(s.get("duration", 0) or 0)
            if s.get("codec_type") == "audio":
                info["has_audio"] = True
    else:  # fallback without ffprobe
        import cv2

        cap = cv2.VideoCapture(path)
        info["width"] = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        info["height"] = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        info["fps"] = cap.get(cv2.CAP_PROP_FPS) or 30.0
        n = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        info["duration"] = n / info["fps"] if n else 0
        info["has_audio"] = True
        cap.release()
    return info


def load_audio(path: str, sr: int = 16000, start: float | None = None, dur: float | None = None) -> np.ndarray:
    """Decode audio to mono float32 at `sr`."""
    cmd = [ffmpeg_bin(), "-nostdin", "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", path]
    if dur is not None:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"]
    r = run(cmd)
    return np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768.0


def smooth(x: np.ndarray, n: int) -> np.ndarray:
    if n <= 1 or len(x) == 0:
        return x
    k = np.ones(n) / n
    pad = n // 2
    xp = np.pad(x, (pad, n - 1 - pad), mode="edge")
    return np.convolve(xp, k, mode="valid")


def robust_z(x: np.ndarray, ref: np.ndarray | None = None) -> np.ndarray:
    ref = x if ref is None or len(ref) == 0 else ref
    med = np.median(ref)
    mad = np.median(np.abs(ref - med)) * 1.4826 + 1e-6
    return (x - med) / mad


def fmt_time(t: float) -> str:
    t = max(0, t)
    m, s = divmod(int(round(t)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def write_json(path, obj):
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default
