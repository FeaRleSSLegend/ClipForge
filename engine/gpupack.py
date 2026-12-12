"""Optional GPU pack for the installed Windows app.

The installer ships CPU-only to stay small. If an NVIDIA GPU is present, Settings offers to download NVIDIA's
CUDA runtime libraries (cuBLAS + cuDNN, the same files setup_gpu.bat installs with pip, about 1.3 GB) straight
from PyPI into the ClipForge data folder. Transcription then runs on the GPU, roughly 10x faster.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path

PACKAGES = [("nvidia-cublas-cu12", None), ("nvidia-cudnn-cu12", "9.")]
_STATE = {"running": False, "progress": 0.0, "message": "", "error": ""}
_LOCK = threading.Lock()


def gpu_dir() -> Path:
    from .pipeline import HOME
    return HOME / "gpu"


def dll_dirs() -> list[Path]:
    return sorted(gpu_dir().glob("nvidia/*/bin"))


def add_dll_dirs():
    if sys.platform != "win32":
        return
    for b in dll_dirs():
        try:
            os.add_dll_directory(str(b))
        except Exception:
            pass
        os.environ["PATH"] = str(b) + os.pathsep + os.environ.get("PATH", "")


def has_nvidia() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0     # needs only the NVIDIA driver
    except Exception:
        return False


def libs_ok() -> bool:
    """Can the CUDA libraries faster-whisper needs be loaded?"""
    if sys.platform != "win32":
        return has_nvidia()
    import ctypes
    add_dll_dirs()
    try:
        ctypes.WinDLL("cublas64_12.dll")
        ctypes.WinDLL("cudnn64_9.dll")
        return True
    except Exception:
        return False


def status() -> dict:
    nv = has_nvidia()
    ok = nv and libs_ok()
    return {"supported": sys.platform == "win32", "nvidia": nv, "ready": ok, **_STATE}


def _wheel_url(name: str, prefix: str | None) -> tuple[str, int]:
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/json", timeout=20) as r:
        info = json.loads(r.read().decode())
    versions = sorted(info["releases"], key=lambda v: [int(x) if x.isdigit() else 0 for x in v.split(".")], reverse=True)
    for v in versions:
        if prefix and not v.startswith(prefix):
            continue
        for f in info["releases"][v]:
            if f["filename"].endswith("win_amd64.whl") and not f.get("yanked"):
                return f["url"], int(f.get("size") or 0)
    raise RuntimeError(f"No Windows download found for {name}")


def install_async():
    with _LOCK:
        if _STATE["running"]:
            return
        _STATE.update(running=True, progress=0.0, message="Starting", error="")
    threading.Thread(target=_install, daemon=True, name="gpu-pack").start()


def _install():
    tmp = gpu_dir() / "_download"
    try:
        tmp.mkdir(parents=True, exist_ok=True)
        plan = [(n, *_wheel_url(n, p)) for n, p in PACKAGES]
        total = sum(s for _, _, s in plan) or 1
        done = 0
        for name, url, size in plan:
            whl = tmp / (name + ".whl")
            with urllib.request.urlopen(url, timeout=60) as r, open(whl, "wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
                    done += len(chunk)
                    _STATE.update(progress=round(min(0.97, done / total), 3),
                                  message=f"Downloading the GPU pack ({done >> 20} of {total >> 20} MB)")
            _STATE["message"] = "Unpacking"
            with zipfile.ZipFile(whl) as z:
                for m in z.namelist():
                    if m.startswith("nvidia/") and "/bin/" in m and m.lower().endswith(".dll"):
                        z.extract(m, gpu_dir())
            whl.unlink(missing_ok=True)
        _STATE.update(progress=1.0, message="GPU pack installed")
        # forget any model that was loaded on the CPU, so the next video uses the GPU
        try:
            from . import transcribe
            transcribe._MODEL_CACHE.clear()
        except Exception:
            pass
    except Exception as e:
        _STATE.update(error=str(e)[:300], message="Download failed")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        _STATE["running"] = False
