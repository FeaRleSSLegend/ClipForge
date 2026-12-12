"""Command-line use (no UI):

  python cli.py "https://youtube.com/watch?v=..."            # find clips, render the top 5
  python cli.py C:\\Videos\\talk.mp4 --top 10 --aspect 9:16 --style neon --grade cinematic --teaser
  python cli.py <source> --list                                # only list the ranked clips
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import pipeline, render  # noqa: E402
from engine.transcribe import all_words  # noqa: E402
from engine.util import read_json  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="ClipForge: long video -> ranked, captioned shorts")
    ap.add_argument("source", help="YouTube/any URL or a local video file")
    ap.add_argument("--top", type=int, default=5, help="how many of the best clips to render")
    ap.add_argument("--list", action="store_true", help="only list clips, do not render")
    ap.add_argument("--min", type=float, default=15)
    ap.add_argument("--max", type=float, default=60)
    ap.add_argument("--clips", type=int, default=20)
    ap.add_argument("--model", default=None, help="whisper size: base / small / medium / large-v3")
    ap.add_argument("--aspect", default="9:16")
    ap.add_argument("--style", default="bold_pop", help="caption style: bold_pop neon comic boxed karaoke clean")
    ap.add_argument("--grade", default="vibrant")
    ap.add_argument("--zoom", default="punchy")
    ap.add_argument("--framing", default="smart")
    ap.add_argument("--teaser", action="store_true", help="open each short with its best moment")
    ap.add_argument("--quality", default="1080")
    a = ap.parse_args()

    opts = {"min_len": a.min, "max_len": a.max, "max_clips": a.clips}
    if a.model:
        opts["whisper_model"] = a.model
    m = pipeline.create_project(a.source, opts)
    pid = m["id"]

    import threading
    import time

    t = threading.Thread(target=pipeline.analyze, args=(pid,))
    t.start()
    last = ""
    while t.is_alive():
        mm = pipeline.get_meta(pid)
        line = f"[{mm.get('progress', 0) * 100:5.1f}%] {mm.get('message', '')}"
        if line != last:
            print(line, flush=True)
            last = line
        time.sleep(0.5)
    mm = pipeline.get_meta(pid)
    if mm["status"] != "ready":
        print("FAILED:", mm.get("error"))
        sys.exit(1)
    clips = pipeline.get_clips(pid)
    print(f"\n{len(clips)} clips from '{mm['title']}':")
    for c in clips:
        print(f"  #{c['rank']:2d}  score {c['score']:2d}  {c['start_label']:>7}  {c['duration']:5.1f}s  {c['title']}")
        print(f"        {'; '.join(c['reasons'][:3])}")
    if a.list:
        return
    d = pipeline.pdir(pid)
    words = all_words(read_json(d / "transcript.json"))
    A = read_json(d / "audio.json")
    sc = read_json(d / "scenes.json", [])
    settings = {"aspect": a.aspect, "caption_style": a.style, "grade": a.grade, "zoom": a.zoom, "framing": a.framing,
                "hook_mode": "teaser" if a.teaser else "natural", "quality": a.quality}
    for c in clips[: a.top]:
        out = d / "renders" / f"{c['rank']:02d}_{c['id']}_{a.aspect.replace(':', 'x')}.mp4"
        print(f"\nRendering #{c['rank']} -> {out}")
        render.render_clip(mm["video_path"], c, words, A, sc, d, out, settings, pipeline.CACHE,
                           lambda p, msg="": print(f"\r  {msg}   ", end="", flush=True))
    print(f"\n\nDone. Files are in {d / 'renders'}")


if __name__ == "__main__":
    main()
