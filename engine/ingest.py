"""Get a video onto disk: local file path or any URL yt-dlp supports (YouTube, TikTok, X, ...)."""
from __future__ import annotations

import os
import re
from pathlib import Path

from .util import ffmpeg_bin


def is_url(s: str) -> bool:
    return bool(re.match(r"^https?://", s.strip(), re.I))


def fetch_audio(source: str, workdir: Path, progress=lambda p, msg="": None,
                cookies_browser: str | None = None) -> tuple[str, dict]:
    """Audio only (~10x smaller than the video): lets transcription start while the video downloads."""
    return fetch(source, workdir, progress, cookies_browser=cookies_browser, audio_only=True)


def fetch(source: str, workdir: Path, progress=lambda p, msg="": None, max_height: int = 1080,
          cookies_browser: str | None = None, audio_only: bool = False) -> tuple[str, dict]:
    """Return (local_path, meta). Downloads URLs into workdir."""
    source = source.strip().strip('"')
    if not is_url(source):
        p = Path(source).expanduser()
        if not p.exists():
            raise FileNotFoundError(f"File not found: {source}")
        return str(p.resolve()), {"title": p.stem, "source": str(p)}

    import yt_dlp

    workdir.mkdir(parents=True, exist_ok=True)
    meta = {"source": source}

    def hook(d):
        if d.get("status") == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if tot:
                progress(min(0.99, d.get("downloaded_bytes", 0) / tot), "Downloading video")
        elif d.get("status") == "finished":
            progress(1.0, "Download finished, merging")

    opts = {
        "format": "ba[ext=m4a]/ba/b" if audio_only else
                  f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/bv*[height<={max_height}]+ba/b[height<={max_height}]/b",
        "outtmpl": str(workdir / ("audio.%(ext)s" if audio_only else "source.%(ext)s")),
        "noplaylist": True,
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "progress_hooks": [hook],
        "ffmpeg_location": os.path.dirname(ffmpeg_bin()),
        "retries": 5,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        # YouTube needs a JS runtime for its player challenges; use whichever is installed
        "js_runtimes": {"deno": {}, "node": {}, "bun": {}},
    }
    if not audio_only:
        opts["merge_output_format"] = "mp4"
    if cookies_browser:
        opts["cookiesfrombrowser"] = (cookies_browser,)
    # On a server there is no browser: a cookies.txt export and/or a proxy can be used instead
    home = Path(os.environ.get("CLIPFORGE_HOME", Path(__file__).resolve().parent.parent / "workspace"))
    cfile = os.environ.get("CLIPFORGE_COOKIES_FILE") or str(home / "cookies.txt")
    if not cookies_browser and os.path.exists(cfile):
        opts["cookiefile"] = cfile
    if os.environ.get("CLIPFORGE_PROXY"):
        opts["proxy"] = os.environ["CLIPFORGE_PROXY"]
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(source, download=True)
            path = ydl.prepare_filename(info)
    except Exception as e:
        msg = str(e)
        if "Sign in" in msg or "bot" in msg.lower() or "cookies" in msg.lower():
            if os.environ.get("CLIPFORGE_MODE", "local") == "hosted":
                msg = ("YouTube blocked this download from the server. Download the video to your device and use "
                       "'Upload a file' instead.")
            else:
                msg += ("\n\nTip: open Settings and set 'Use cookies from browser' to a browser where you're signed in "
                        "to YouTube (Firefox works best), or download the video and give the file path instead.")
        elif "js" in msg.lower() and "runtime" in msg.lower():
            msg += "\n\nTip: install Deno (winget install DenoLand.Deno) or Node.js, then try again."
        raise RuntimeError(msg) from None
    if not os.path.exists(path):
        cands = sorted(workdir.glob("audio.*" if audio_only else "source.*"), key=lambda p: p.stat().st_size, reverse=True)
        cands = [c for c in cands if c.suffix.lower() not in (".part", ".ytdl", ".json")]
        if not cands:
            raise RuntimeError("Download finished but no video file was found.")
        path = str(cands[0])
    meta.update({
        "title": info.get("title") or "video",
        "uploader": info.get("uploader"),
        "duration": info.get("duration"),
        "webpage_url": info.get("webpage_url"),
    })
    # YouTube 'most replayed' heatmap: real audience attention data, when available
    hm = info.get("heatmap")
    if hm:
        meta["heatmap"] = [{"start": h.get("start_time"), "end": h.get("end_time"), "value": h.get("value")} for h in hm]
    return path, meta
