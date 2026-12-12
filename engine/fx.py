"""Edit decisions shared by the renderer and the live preview: the clip timeline (teaser + jump cuts that
remove pauses and filler words) and the zoom plan (smooth push-ins on emphasis moments, quick punches)."""
from __future__ import annotations

import re

import numpy as np

FILLERS = {"um", "uh", "erm", "er", "hmm", "mm", "uhm", "umm", "ah"}
EMPHASIS = re.compile(
    r"\b(do you (see|hear|understand|get)|did you (see|hear|get)|you hear me|are you (listening|with me)|"
    r"listen( to me)?|watch this|look at (this|me)|here'?s the thing|pay attention|i'?m telling you|"
    r"the truth is|let me tell you|say amen|can i get an amen|somebody shout|i promise you|believe me|"
    r"you know what|guess what|think about (it|this|that)|imagine( this)?|this is (big|huge|crazy|important)|"
    r"wait for it|no way|are you serious|that'?s (crazy|insane|wild))\b", re.I)


def _tok(s: str) -> str:
    return re.sub(r"[^a-z']", "", s.lower())


def tighten(start: float, end: float, words: list[dict], analysis: dict | None, max_gap: float = 0.45) -> list[tuple]:
    """Split [start, end] into kept pieces: drops silences longer than max_gap and filler words,
    but never cuts through laughter or applause (that's the payoff)."""
    ws = [w for w in words if w["start"] >= start - 0.05 and w["start"] < end]
    if len(ws) < 3:
        return [(start, end)]
    hop = (analysis or {}).get("hop", 0.1)
    laugh = np.asarray((analysis or {}).get("laugh", []), float)

    from .audio import laugh_events

    events = laugh_events(laugh, 0.45, 1.0) if len(laugh) else []

    def laughing(a, b):  # a real laugh (>= 1 s) covers most of this gap: keep it, it's the payoff
        return any(min(b, e) - max(a, s) > 0.5 * (b - a) for s, e, _ in events)

    keep = [w for w in ws if _tok(w["text"]) not in FILLERS]
    if not keep:
        return [(start, end)]
    pieces = []
    a = max(start, keep[0]["start"] - 0.15)
    prev_end = keep[0]["end"]
    for w in keep[1:]:
        gap = w["start"] - prev_end
        if gap > max_gap and not laughing(prev_end, w["start"]):
            pieces.append((a, prev_end + 0.12))
            a = w["start"] - 0.1
        elif gap > 0.15 and any(_tok(f["text"]) in FILLERS and prev_end - 0.02 <= f["start"] < w["start"] for f in ws):
            # a filler word sits in this gap: cut it out
            pieces.append((a, prev_end + 0.06))
            a = w["start"] - 0.06
        prev_end = w["end"]
    pieces.append((a, min(end, max(prev_end + 0.35, end))))
    out = []
    for p in pieces:
        p = (round(max(start, p[0]), 3), round(min(end, p[1]), 3))
        if p[1] - p[0] < 0.12:
            continue
        if out and p[0] - out[-1][1] < 0.08:
            out[-1] = (out[-1][0], p[1])
        else:
            out.append(p)
    return out or [(start, end)]


def timeline(clip: dict, S: dict, words: list[dict], analysis: dict | None, duration: float | None = None):
    """Source pieces making up the short, in order. Returns (segments, has_teaser)."""
    start = float(S.get("start") if S.get("start") is not None else clip["start"])
    end = float(S.get("end") if S.get("end") is not None else clip["end"])
    if duration:
        end = min(end, duration)
    main = tighten(start, end, words, analysis) if S.get("tighten") else [(start, end)]
    teaser = clip.get("teaser")
    if S.get("hook_mode") == "teaser" and teaser and start <= teaser["start"] < teaser["end"] <= end + 0.01:
        return [(teaser["start"], teaser["end"])] + main, True
    return main, False


def map_words(segs, words):
    out, off = [], 0.0
    for (a, b) in segs:
        for w in words:
            if a - 0.05 <= w["start"] < b and w["end"] <= b + 0.3:
                if _tok(w["text"]) in FILLERS and len(segs) > 1:
                    continue
                out.append({**w, "start": round(max(w["start"], a) - a + off, 3), "end": round(min(w["end"], b) - a + off, 3)})
        off += b - a
    return out, off


ZOOM_STYLES = {
    #          push-in per segment, event amplitude, default attack/release (s)
    "off": (0.0, 0.0, 0.5, 0.6),
    "subtle": (0.02, 0.06, 0.6, 0.7),
    "smooth": (0.03, 0.12, 0.55, 0.7),   # camera eases in with a whoosh, holds, eases back
    "punchy": (0.05, 0.14, 0.12, 0.35),  # quick snap
}


def zoom_plan(segs, analysis, words_out, mode: str) -> list[dict]:
    """Zoom events on the output timeline: {t (start), a (attack), h (hold), r (release), amp, why}."""
    if mode not in ZOOM_STYLES or mode == "off":
        return []
    _, amp, att, rel = ZOOM_STYLES[mode]
    hop = analysis.get("hop", 0.1) if analysis else 0.1
    laugh = np.asarray((analysis or {}).get("laugh", []), float)
    loud = np.asarray((analysis or {}).get("loud_z", []), float)
    total = sum(b - a for a, b in segs)
    cands = []  # (priority, start, end, why)
    # sentences on the output timeline
    sent, cur = [], []
    for w in words_out:
        cur.append(w)
        if re.search(r"[.!?]['\")]*$", w["text"]):
            sent.append(cur)
            cur = []
    if cur:
        sent.append(cur)
    for s in sent:
        text = " ".join(w["text"] for w in s)
        t0, t1 = s[0]["start"], s[-1]["end"]
        m = EMPHASIS.search(text)
        if m:
            # start the push on the word where the phrase begins
            k = len(text[: m.start()].split())
            ts = s[min(k, len(s) - 1)]["start"]
            cands.append((3.0, ts, t1, "emphasis"))
        elif text.rstrip().endswith("?") and len(s) <= 10:
            cands.append((2.5, t0, t1, "question"))
        elif text.rstrip().endswith("!"):
            cands.append((1.5, t0, t1, "exclaim"))
    off = 0.0
    for (a, b) in segs:
        i0, i1 = int(a / hop), int(b / hop)
        for i in range(max(1, i0), min(i1, len(laugh) - 1)):
            if laugh[i] > 0.5 and laugh[i - 1] <= 0.5:
                t = off + i * hop - a
                cands.append((2.0, t - 0.6, t + 1.5, "laugh"))
        for i in range(max(1, i0 + 2), min(i1, len(loud) - 1)):
            if loud[i] > 2.3 and loud[i] >= loud[i - 1] and loud[i] >= loud[i + 1]:
                t = off + i * hop - a
                cands.append((1.0 + min(1.0, (loud[i] - 2.3) / 2), t - 0.2, t + 0.8, "energy"))
        off += b - a
    cands.sort(key=lambda c: -c[0])
    chosen = []
    budget = max(1, int(total / 5.5))
    for pr, ts, te, why in cands:
        ts = max(0.3, ts)
        if ts > total - 1.2:
            continue
        h = float(np.clip(te - ts - att + 0.3, 0.6, 2.6)) if mode != "punchy" else 1.2
        ev = {"t": round(ts, 3), "a": att, "h": round(h, 3), "r": rel, "amp": amp, "why": why}
        e_end = ts + att + h + rel
        if all(ts > c["t"] + c["a"] + c["h"] + c["r"] + 0.8 or e_end + 0.8 < c["t"] for c in chosen):
            chosen.append(ev)
        if len(chosen) >= budget:
            break
    return sorted(chosen, key=lambda e: e["t"])


def _ease(x):
    return x * x * (3 - 2 * x)


def zoom_at(t: float, events: list[dict], segs, mode: str) -> float:
    push = ZOOM_STYLES.get(mode, ZOOM_STYLES["off"])[0]
    v, off = 1.0, 0.0
    for a, b in segs:  # slow push-in across each piece
        if off <= t < off + (b - a):
            v += push * (t - off) / max(1e-6, b - a)
        off += b - a
    for e in events:
        d = t - e["t"]
        if d < 0:
            continue
        if d < e["a"]:
            v += e["amp"] * _ease(d / e["a"])
        elif d < e["a"] + e["h"]:
            v += e["amp"]
        elif d < e["a"] + e["h"] + e["r"]:
            v += e["amp"] * (1 - _ease((d - e["a"] - e["h"]) / e["r"]))
    return v


def sfx_times(events: list[dict], segs, has_teaser: bool) -> list[float]:
    """Where the whooshes land: as each zoom moves in, and on the teaser -> start cut."""
    ts = [e["t"] + e["a"] * 0.6 for e in events]
    if has_teaser:
        ts.append(segs[0][1] - segs[0][0])
    return ts


def srt(words_out: list[dict], max_words: int = 7) -> str:
    def ts(t):
        ms = int(round(max(0, t) * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    lines, cur, n = [], [], 1
    for w in words_out:
        cur.append(w)
        if len(cur) >= max_words or re.search(r"[.!?]$", w["text"]):
            lines.append(f"{n}\n{ts(cur[0]['start'])} --> {ts(cur[-1]['end'])}\n{' '.join(x['text'] for x in cur)}\n")
            n += 1
            cur = []
    if cur:
        lines.append(f"{n}\n{ts(cur[0]['start'])} --> {ts(cur[-1]['end'])}\n{' '.join(x['text'] for x in cur)}\n")
    return "\n".join(lines)
