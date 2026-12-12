"""Find short-worthy moments and rank them.

Scoring follows the same four ideas the commercial tools grade on (Hook / Flow / Value / Trend),
built from signals we can measure:
  Hook  - the first ~3 s: curiosity words, questions, 'you', numbers, bold claims, energy,
          and NOT starting mid-thought ("and", "so", "um"...).
  Flow  - starts and ends on sentence boundaries, ends on a complete thought, no dead air.
  Value - emotion & reaction: laughter/applause, loudness peaks, excitement, emotional words,
          a story shape, a payoff near the end, and YouTube 'most replayed' data when present.
  Pace  - words per second in the sweet spot, little silence, length near 20-45 s.
Ads, sponsor reads and 'subscribe' outros are pushed down.
"""
from __future__ import annotations

import math
import re

import numpy as np

from .audio import HOP, laugh_events
from .util import fmt_time

# ---------- lexicons ----------
HOOK_WORDS = {
    "secret": 1.0, "secrets": 1.0, "nobody": 0.9, "never": 0.6, "truth": 0.9, "mistake": 0.9, "mistakes": 0.9,
    "stop": 0.8, "why": 0.7, "how": 0.4, "biggest": 0.9, "worst": 0.8, "best": 0.6, "most": 0.4,
    "everyone": 0.5, "everybody": 0.5, "imagine": 0.8, "crazy": 0.8, "insane": 0.9, "wild": 0.7,
    "craziest": 1.0, "shocking": 0.9, "actually": 0.3, "literally": 0.3, "wrong": 0.6, "lie": 0.8, "lied": 0.8,
    "real": 0.3, "only": 0.4, "hack": 0.7, "trick": 0.6, "warning": 0.8, "dangerous": 0.8, "illegal": 0.8,
    "rich": 0.6, "money": 0.5, "million": 0.7, "billion": 0.7, "dollars": 0.4, "free": 0.4, "quit": 0.6,
    "fired": 0.7, "died": 0.7, "dead": 0.6, "hate": 0.6, "love": 0.4, "afraid": 0.6, "scared": 0.6,
    "honestly": 0.4, "unpopular": 0.9, "controversial": 0.9, "regret": 0.8, "changed": 0.5, "first": 0.2,
}
HOOK_PHRASES = [
    (r"\bhere'?s (the|what|why|how)\b", 0.8), (r"\bno one (tells|talks|knows)\b", 1.0),
    (r"\bi can'?t believe\b", 0.9), (r"\bwhat if\b", 0.7), (r"\bthe (real )?reason\b", 0.7),
    (r"\bthis is (why|how|the)\b", 0.6), (r"\byou('re| are) (doing|using) it wrong\b", 1.0),
    (r"\bthe (number one|#1|one) thing\b", 0.8), (r"\bnobody (tells|talks)\b", 1.0), (r"\bstop (doing|using|scrolling)\b", 0.9),
    (r"\bdid you know\b", 0.8), (r"\bi was (so|about to)\b", 0.5), (r"\bturns out\b", 0.6), (r"\bfun fact\b", 0.7),
]
BAD_STARTS = {"and", "but", "so", "because", "um", "uh", "like", "also", "then", "anyway", "okay", "ok", "yeah",
              "well", "which", "or", "cause", "plus", "although", "mm", "hmm", "right"}
DANGLING_PRONOUNS = {"he", "she", "they", "it", "that", "those", "him", "her", "them", "these"}
BAD_ENDS = {"and", "but", "so", "because", "the", "a", "an", "to", "of", "or", "with", "for", "that", "if", "like",
            "my", "your", "our", "is", "was", "um", "uh", "i", "we", "you"}
EMO_WORDS = {
    "amazing", "awesome", "incredible", "unbelievable", "crazy", "insane", "wild", "hilarious", "funny", "terrible",
    "horrible", "disgusting", "beautiful", "love", "hate", "angry", "furious", "scared", "terrified", "shocked",
    "cried", "crying", "screamed", "screaming", "laughed", "laughing", "panic", "obsessed", "worst", "best", "never",
    "literally", "dead", "died", "killed", "destroyed", "genius", "stupid", "ridiculous", "absolutely", "insanely",
    "wow", "omg", "damn", "dude", "bro", "seriously", "honestly", "massive", "huge", "perfect", "nightmare",
}
STORY_PAT = re.compile(r"\b(one time|i remember|when i was|i was|so i|and then|turns out|suddenly|that'?s when|the next day|i told)\b", re.I)
AD_PAT = re.compile(r"\b(sponsor(ed)?|promo code|discount code|link in (the )?(bio|description)|subscribe|patreon|"
                    r"like and subscribe|smash that|this episode is brought|use code|check out our|merch|hit the bell)\b", re.I)
FILLERS = {"um", "uh", "erm", "hmm", "mm"}
NUM_WORDS = {"one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "hundred", "thousand",
             "million", "billion", "twenty", "thirty", "fifty", "ninety", "percent"}


SERMON_WORDS = {
    "god": 0.5, "jesus": 0.6, "lord": 0.4, "faith": 0.6, "pray": 0.5, "prayer": 0.5, "blessing": 0.6, "blessed": 0.5,
    "miracle": 0.9, "miracles": 0.9, "testimony": 0.8, "testimonies": 0.8, "destiny": 0.7, "purpose": 0.5,
    "devil": 0.7, "enemy": 0.5, "heaven": 0.5, "hell": 0.7, "grace": 0.5, "favour": 0.6, "favor": 0.6,
    "breakthrough": 0.8, "anointing": 0.7, "declare": 0.7, "decree": 0.8, "scripture": 0.5, "bible": 0.5,
    "sin": 0.5, "repent": 0.7, "salvation": 0.6, "spirit": 0.4, "heal": 0.6, "healing": 0.6, "healed": 0.7,
    "deliverance": 0.8, "restore": 0.6, "promise": 0.5, "covenant": 0.6, "glory": 0.4, "victory": 0.6,
}
SERMON_PHRASES = re.compile(r"\b(the bible says|it is written|i decree|i declare|somebody shout|say amen|"
                            r"turn to your neighbou?r|if you believe|god (said|told|will|is)|in the name of jesus)\b", re.I)
PROFILE = {"name": "general", "focus": []}
STOP = set("""a an the and or but so to of in on at for with from by as is are was were be been being it its this that these
those i you he she we they me him her us them my your his our their what which who whom whose when where why how all any
both each few more most other some such no nor not only own same than too very can will just should now there here then
about into over after before again further once do does did doing have has had having would could also like really
going gonna got get know yeah okay well thing things people say said one two let make made way see come want""".split())


def _focus_terms(q: str) -> list[str]:
    terms = [t for t in re.findall(r"[a-z']{3,}", (q or "").lower()) if t not in STOP]
    return [t[: max(4, len(t) - 2)] for t in terms]  # crude stem: 'marriage' -> 'marria', 'praying' -> 'pray'



def _tok(s: str) -> str:
    return re.sub(r"[^a-z0-9']", "", s.lower())


def build_sentences(words: list[dict]) -> list[dict]:
    sents, cur = [], []
    for i, w in enumerate(words):
        cur.append(i)
        nxt = words[i + 1] if i + 1 < len(words) else None
        gap = (nxt["start"] - w["end"]) if nxt else 9
        end_punct = bool(re.search(r"[.!?…]['\")\]]*$", w["text"]))
        dur = w["end"] - words[cur[0]]["start"]
        soft = bool(re.search(r"[,;:—-]$", w["text"])) and dur > 12
        if end_punct or gap > 0.75 or soft or dur > 20 or nxt is None:
            sents.append(cur)
            cur = []
    out = []
    for idx in sents:
        ws = [words[i] for i in idx]
        text = " ".join(w["text"] for w in ws)
        out.append({"start": ws[0]["start"], "end": ws[-1]["end"], "w0": idx[0], "w1": idx[-1], "text": text,
                    "terminal": text.rstrip()[-1:] in ".!?…"})
    return out


def hook_strength(text: str) -> tuple[float, list[str]]:
    """0..1 how hooky a line is, plus the reasons."""
    toks = [_tok(t) for t in text.split()]
    toks = [t for t in toks if t]
    if not toks:
        return 0.0, []
    s, why = 0.0, []
    lex = {**HOOK_WORDS, **SERMON_WORDS} if PROFILE["name"] == "sermon" else HOOK_WORDS
    hits = [t for t in toks if t in lex]
    if hits:
        s += min(0.55, sum(lex[t] for t in hits) * 0.3)
        why.append("hook words: " + ", ".join(dict.fromkeys(hits[:3])))
    if PROFILE["name"] == "sermon" and SERMON_PHRASES.search(text):
        s += 0.25
        why.append("strong declaration")
    low = text.lower()
    for pat, wgt in HOOK_PHRASES:
        if re.search(pat, low):
            s += 0.3 * wgt
            why.append("bold opener")
            break
    if "?" in text:
        s += 0.25
        why.append("opens with a question")
    if any(t in ("you", "your", "you're", "youre") for t in toks):
        s += 0.12
        why.append("talks to the viewer")
    if any(t.isdigit() or t in NUM_WORDS for t in toks):
        s += 0.12
        why.append("specific number")
    if "!" in text:
        s += 0.08
    if toks[0] in BAD_STARTS:
        s -= 0.3
    elif toks[0] in DANGLING_PRONOUNS:
        s -= 0.12
    if len(toks) > 22:
        s -= 0.1
    return float(np.clip(s, 0, 1)), why


def _sig(x, mid, scale):
    return 1 / (1 + math.exp(-(x - mid) / scale))


def _arr(a, t0, t1):
    i0, i1 = max(0, int(t0 / HOP)), max(int(t0 / HOP) + 1, int(t1 / HOP))
    return a[i0:i1]


def score_window(t0: float, t1: float, words: list[dict], sents: list[dict], s0: int, s1: int, A: dict,
                 heat: np.ndarray | None) -> dict:
    loud, laugh, excite = A["loud_z"], A["laugh"], A["excite"]
    dur = t1 - t0
    ws = words[sents[s0]["w0"]: sents[s1]["w1"] + 1]
    text = " ".join(w["text"] for w in ws)
    toks = [_tok(w["text"]) for w in ws]
    reasons = []

    # ---- HOOK (first ~3.5 s) ----
    first_text = " ".join(w["text"] for w in ws if w["start"] < t0 + 3.5) or sents[s0]["text"]
    h_txt, h_why = hook_strength(first_text if len(first_text.split()) >= 3 else sents[s0]["text"])
    e3 = _arr(loud, t0, t0 + 3)
    h_energy = _sig(float(np.mean(e3)) if len(e3) else 0, 0.3, 0.6)
    first_word_t = ws[0]["start"] - t0 if ws else 3
    words3 = sum(1 for w in ws if w["start"] < t0 + 3)
    h_fast = min(1.0, words3 / 8)
    hook = 0.55 * h_txt + 0.25 * h_energy + 0.2 * h_fast - (0.2 if first_word_t > 1.2 else 0)
    hook = float(np.clip(hook + 0.15, 0, 1))
    reasons += [r.capitalize() for r in h_why[:2]]

    # ---- FLOW ----
    flow = 0.45
    if sents[s1]["terminal"]:
        flow += 0.3
    if toks and toks[-1] in BAD_ENDS:
        flow -= 0.3
    if toks and toks[0] in BAD_STARTS:
        flow -= 0.2
    gaps = [ws[i + 1]["start"] - ws[i]["end"] for i in range(len(ws) - 1)]
    max_gap = max(gaps) if gaps else 0
    if max_gap > 2.5:
        flow -= 0.25
    elif max_gap < 1.2:
        flow += 0.1
    n_s = s1 - s0 + 1
    if 2 <= n_s <= 10:
        flow += 0.1
    flow = float(np.clip(flow, 0, 1))
    if sents[s1]["terminal"] and flow > 0.7:
        reasons.append("Ends on a complete thought")

    # ---- VALUE / EMOTION ----
    la = _arr(laugh, t0, t1 + 1.5)
    lev = laugh_events(np.asarray(la), 0.45, 1.0)
    laugh_secs = sum(e - s for s, e, _ in lev)
    v_laugh = min(1.0, laugh_secs / 3.0) * (0.6 + 0.4 * (max([p for *_, p in lev], default=0)))
    lz = _arr(loud, t0, t1)
    peaks = float((lz > 1.5).mean()) if len(lz) else 0
    v_peak = min(1.0, peaks * 6) * 0.6 + _sig(float(np.percentile(lz, 95)) if len(lz) else 0, 1.6, 0.5) * 0.4
    ex = _arr(excite, t0, t1)
    v_excite = float(ex.max()) if len(ex) else 0
    emo = sum(1 for t in toks if t in EMO_WORDS)
    v_emo = min(1.0, emo / max(4, len(toks) / 12))
    v_excl = min(1.0, text.count("!") / 2)
    v_story = 0.6 if STORY_PAT.search(text) else 0.0
    # payoff: reaction or peak in the last 35%
    tail = _arr(laugh, t0 + 0.65 * dur, t1 + 1.5)
    tail_l = _arr(loud, t0 + 0.65 * dur, t1)
    payoff = max(float(tail.max()) if len(tail) else 0, _sig(float(tail_l.max()) if len(tail_l) else 0, 2.0, 0.4) * 0.7)
    value = (0.34 * v_laugh + 0.18 * v_peak + 0.10 * v_excite + 0.14 * v_emo + 0.06 * v_excl
             + 0.08 * v_story + 0.10 * payoff)
    value = float(np.clip(value * 1.6, 0, 1))
    for s, e, p in lev[:2]:
        reasons.append(f"Laughter at {fmt_time(s + t0)}")
    if v_peak > 0.6:
        reasons.append("High-energy delivery")
    if v_emo > 0.5:
        reasons.append("Emotional language")
    if payoff > 0.6 and not lev:
        reasons.append("Strong payoff at the end")
    if v_story:
        reasons.append("Story moment")

    # ---- PACE ----
    speech_t = sum(w["end"] - w["start"] for w in ws)
    wps = len(ws) / max(1, dur)
    p_wps = math.exp(-((wps - 3.0) / 1.1) ** 2)
    p_sil = min(1.0, speech_t / max(1, dur) / 0.75)
    p_len = math.exp(-((dur - 32) / 22) ** 2)
    fill = sum(1 for t in toks if t in FILLERS) / max(1, len(toks))
    pace = float(np.clip(0.4 * p_wps + 0.3 * p_sil + 0.3 * p_len - fill * 3, 0, 1))
    if p_wps > 0.8:
        reasons.append(f"Tight pacing ({wps:.1f} words/s)")

    # ---- TREND / audience data ----
    trend = None
    if heat is not None and len(heat):
        hv = _arr(heat, t0, t1)
        if len(hv):
            trend = float(np.clip((hv.mean() - np.median(heat)) / (np.percentile(heat, 95) - np.median(heat) + 1e-6), 0, 1))
            if trend > 0.5:
                reasons.append("Most-replayed part on YouTube")

    raw = 0.30 * hook + 0.15 * flow + 0.37 * value + 0.18 * pace
    if PROFILE["name"] == "sermon":
        mu = _arr(A["music"], t0, t1) if "music" in A else np.zeros(0)
        if len(mu) and float((mu > 0.5).mean()) > 0.4:
            raw *= 0.5
            reasons.append("Mostly music/singing (penalised in sermon mode)")
        if SERMON_PHRASES.search(text):
            raw += 0.04
    if trend is not None:
        raw = 0.75 * raw + 0.25 * trend
    if PROFILE["focus"]:
        hits = [t for t in toks if any(t.startswith(f) for f in PROFILE["focus"])]
        if hits:
            raw *= 1.0 + 0.6 * min(1.0, len(hits) / 3)
            reasons.insert(0, "Matches your topic: " + ", ".join(dict.fromkeys(hits[:3])))
        else:
            raw *= 0.45
    ads = len(AD_PAT.findall(text))
    if ads:
        raw *= 0.55 if ads == 1 else 0.35
        reasons.append("Contains promo / outro (penalised)")
    return {"start": round(t0, 2), "end": round(t1, 2), "duration": round(dur, 2), "raw": raw, "text": text,
            "parts": {"hook": round(hook, 3), "flow": round(flow, 3), "value": round(value, 3), "pace": round(pace, 3),
                      **({"trend": round(trend, 3)} if trend is not None else {})},
            "reasons": list(dict.fromkeys(reasons))[:5], "s0": s0, "s1": s1}


def _heat_array(meta: dict, n: int) -> np.ndarray | None:
    hm = meta.get("heatmap") if meta else None
    if not hm:
        return None
    a = np.zeros(n)
    for h in hm:
        i0, i1 = int((h["start"] or 0) / HOP), int((h["end"] or 0) / HOP)
        a[i0:max(i0 + 1, i1)] = h["value"] or 0
    return a


def find_moments(words: list[dict], A: dict, duration: float, meta: dict | None = None, scene_cuts=None,
                 min_len: float = 15, max_len: float = 60, max_clips: int = 20, profile: str = "general",
                 focus: str = "") -> list[dict]:
    PROFILE["name"] = profile if profile in ("sermon",) else "general"
    PROFILE["focus"] = _focus_terms(focus)
    A = {k: np.asarray(v, float) for k, v in A.items() if isinstance(v, list)}
    n0 = len(A.get("loud_z", []))
    for k in ("laugh", "excite", "music"):
        if k not in A or len(A[k]) != n0:
            A[k] = np.zeros(n0)
    n = len(A["loud_z"])
    heat = _heat_array(meta or {}, n)
    if len(words) < 25:
        return _find_no_speech(A, duration, heat, scene_cuts or [], min_len, max_len, max_clips)
    sents = build_sentences(words)
    cands = []
    for i in range(len(sents)):
        for j in range(i, len(sents)):
            t0 = sents[i]["start"]
            t1 = sents[j]["end"]
            if t1 - t0 > max_len:
                break
            if t1 - t0 < min_len:
                continue
            c = score_window(t0, t1, words, sents, i, j, A, heat)
            cands.append(c)
    if not cands:  # very short video: take everything
        c = score_window(sents[0]["start"], sents[-1]["end"], words, sents, 0, len(sents) - 1, A, heat)
        cands = [c]
    cands.sort(key=lambda c: c["raw"], reverse=True)
    chosen = []
    for c in cands:
        ok = True
        for d in chosen:
            ov = min(c["end"], d["end"]) - max(c["start"], d["start"])
            if ov > 0.2 * min(c["duration"], d["duration"]):
                ok = False
                break
        if ok:
            chosen.append(c)
        if len(chosen) >= max_clips:
            break
    return _finalize(chosen, cands, words, sents, A, scene_cuts)


def _find_no_speech(A, duration, heat, cuts, min_len, max_len, max_clips):
    """Music / gameplay / no dialogue: slide windows and score reaction + energy + cuts."""
    loud, laugh, excite = A["loud_z"], A["laugh"], A["excite"]
    cands = []
    for L in sorted({max(min_len, 20.0), 30.0, min(max_len, 45.0)}):
        t = 0.0
        while t + L <= duration + 0.1:
            lz = _arr(loud, t, t + L)
            la = _arr(laugh, t, t + L)
            ex = _arr(excite, t, t + L)
            n_cuts = sum(1 for c in cuts if t < c < t + L)
            v = (0.35 * min(1, float((la > 0.45).mean()) * 8) + 0.3 * min(1, float((lz > 1.5).mean()) * 5)
                 + 0.15 * (float(ex.max()) if len(ex) else 0) + 0.2 * min(1, n_cuts / (L / 4)))
            raw = 0.7 * v + 0.3 * math.exp(-((L - 30) / 20) ** 2)
            if heat is not None:
                hv = _arr(heat, t, t + L)
                raw = 0.6 * raw + 0.4 * float(hv.mean() / (heat.max() + 1e-6))
            cands.append({"start": round(t, 2), "end": round(min(duration, t + L), 2), "duration": round(L, 2),
                          "raw": raw, "text": "", "parts": {"hook": round(min(1, float(np.mean(_arr(loud, t, t + 3))) / 2 + 0.4), 3),
                                                            "flow": 0.5, "value": round(min(1, v * 1.5), 3), "pace": round(min(1, n_cuts / (L / 5)), 3)},
                          "reasons": (["Big reaction moment"] if (la > 0.45).any() else []) + (["Fast cutting"] if n_cuts > L / 5 else []),
                          "s0": -1, "s1": -1})
            t += 5.0
    cands.sort(key=lambda c: c["raw"], reverse=True)
    chosen = []
    for c in cands:
        if all(min(c["end"], d["end"]) - max(c["start"], d["start"]) <= 0.2 * min(c["duration"], d["duration"]) for d in chosen):
            chosen.append(c)
        if len(chosen) >= max_clips:
            break
    return _finalize(chosen, cands, [], [], A)


def _grade(x: float) -> str:
    return "A" if x >= 0.78 else "B" if x >= 0.6 else "C" if x >= 0.42 else "D"


def _finalize(chosen, cands, words, sents, A, cuts=None):
    cuts = sorted(cuts or [])
    raws = np.array([c["raw"] for c in cands])
    out = []
    for c in chosen:
        pct = float((raws <= c["raw"]).mean())
        score = 30 + 69 * (0.55 * min(1.0, c["raw"] / 0.75) + 0.45 * pct)
        c["score"] = int(round(min(99, max(1, score))))
        c["grades"] = {k: _grade(v) for k, v in c["parts"].items()}
        # extend the end a little to include a reaction (laugh) that follows the last word
        la = A["laugh"]
        i = int(c["end"] / HOP)
        j = i
        while j < len(la) and j < i + int(3.0 / HOP) and la[j] > 0.4:
            j += 1
        tail = (j - i) * HOP
        c["end"] = round(c["end"] + max(0.35, min(3.0, tail + 0.2)), 2)
        c["start"] = round(max(0, c["start"] - 0.12), 2)
        # never open/close on a few frames of a neighbouring shot
        for cu in cuts:
            if c["start"] < cu <= c["start"] + 0.6:
                c["start"] = round(cu + 0.04, 2)
            if c["end"] - 0.6 <= cu < c["end"] and not any(cu < w["end"] < c["end"] for w in words if w["start"] < c["end"]):
                c["end"] = round(cu - 0.04, 2)
        c["duration"] = round(c["end"] - c["start"], 2)
        if words and c["s0"] >= 0:
            c.update(hook_options(c, words, sents, A))
        else:
            c.update({"title": "Wait for it...", "hook_suggestions": ["Wait for it...", "Watch till the end", "This got out of hand"],
                      "alt_starts": [], "teaser": _teaser_no_speech(c, A)})
        c["post"] = post_kit(c)
        c.pop("raw", None)
        out.append(c)
    out.sort(key=lambda c: c["score"], reverse=True)
    used = set()
    for c in out:  # no two clips share a title
        for h in c.get("hook_suggestions", []):
            if h.lower() not in used:
                c["title"] = h
                c["hook_suggestions"] = [h] + [x for x in c["hook_suggestions"] if x != h]
                break
        used.add(c["title"].lower())
    for k, c in enumerate(out):
        c["id"] = f"c{k + 1:02d}"
        c["rank"] = k + 1
    return out


def post_kit(c: dict) -> dict:
    """Ready-to-paste caption + hashtags for TikTok / Reels / Shorts."""
    text = c.get("text") or ""
    toks = [_tok(t) for t in text.split()]
    freq = {}
    for t in toks:
        if len(t) >= 4 and t not in STOP and t not in FILLERS and not t.isdigit():
            freq[t] = freq.get(t, 0) + 1
    top = [w for w, _ in sorted(freq.items(), key=lambda kv: (-kv[1], -len(kv[0])))[:4]]
    tags = ["#" + w for w in top]
    if PROFILE["name"] == "sermon":
        tags += ["#sermon", "#faith", "#church"]
    tags += ["#shorts", "#reels", "#fyp"]
    sents = re.split(r"(?<=[.!?])\s+", text.strip())
    desc = ""
    for sn in sents:
        if len(desc) + len(sn) > 160:
            break
        desc = (desc + " " + sn).strip()
    title = c.get("title") or ""
    return {"caption": f"{title}\n\n{desc}".strip(), "hashtags": " ".join(dict.fromkeys(tags))}


def _clean_line(s: str, max_words: int = 9) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    toks = s.split()
    while toks and _tok(toks[0]) in BAD_STARTS | FILLERS:
        toks = toks[1:]
    if not toks:
        return ""
    if len(toks) > max_words:
        toks = toks[:max_words]
        while toks and _tok(toks[-1]) in BAD_ENDS:
            toks = toks[:-1]
        line = " ".join(toks).rstrip(",;:") + "..."
    else:
        line = " ".join(toks)
    line = re.sub(r"[,;:]$", "", line)
    return line[0].upper() + line[1:] if line else line


def hook_options(c, words, sents, A):
    s_in = list(range(c["s0"], c["s1"] + 1))
    scored = []
    for si in s_in:
        hs, _ = hook_strength(sents[si]["text"])
        scored.append((hs, si))
    scored.sort(reverse=True)
    sugg = []
    first = _clean_line(sents[c["s0"]]["text"])
    best = _clean_line(sents[scored[0][1]]["text"]) if scored else ""
    if best:
        sugg.append(best)
    if first and first not in sugg and hook_strength(first)[0] > 0.25:
        sugg.append(first)
    q = next((sents[si]["text"] for si in s_in if "?" in sents[si]["text"]), None)
    if q:
        ql = _clean_line(q, 10)
        if ql and ql not in sugg:
            sugg.append(ql)
    if any("Laughter" in r for r in c["reasons"]):
        sugg.append("Wait for the ending...")
    for s in scored[1:3]:
        l = _clean_line(sents[s[1]]["text"])
        if l and l not in sugg:
            sugg.append(l)
    if not sugg:
        sugg = [first or "Watch this"]
    # alternative opening lines (pick a stronger hook to start on)
    alts = []
    for si in s_in:
        st = sents[si]["start"]
        if st - c["start"] > 0.5 * c["duration"] or c["end"] - st < 12:
            break
        hs, _ = hook_strength(sents[si]["text"])
        alts.append({"start": round(max(0, st - 0.12), 2), "text": _clean_line(sents[si]["text"], 14), "hook": round(hs, 2)})
    return {"title": sugg[0], "hook_suggestions": sugg[:5], "alt_starts": alts[:6], "teaser": _teaser(c, words, sents, A)}


def _teaser(c, words, sents, A):
    """Most intense 1.5-4 s moment in the back half -> can be flashed at the start as a hook."""
    laugh, loud = np.asarray(A["laugh"]), np.asarray(A["loud_z"])
    t0 = c["start"] + 0.3 * c["duration"]
    t1 = c["end"]
    i0, i1 = int(t0 / HOP), int(t1 / HOP)
    if i1 - i0 < 10:
        return None
    sig = laugh[i0:i1] * 2 + np.clip(loud[i0:i1], 0, 4) / 4
    pk = i0 + int(np.argmax(sig))
    tp = pk * HOP
    # the sentence leading into that peak (the punchline), else a 3 s window
    cand = [s for s in sents if s["start"] <= tp + 0.3 and s["start"] >= t0 - 1 and s["end"] >= tp - 3]
    if cand:
        s = cand[-1] if cand[-1]["start"] <= tp else cand[0]
        a, b = s["start"], min(max(s["end"], tp) + 0.6, s["start"] + 4.0)
        if b - a < 1.5:
            a = max(c["start"], b - 2.5)
    else:
        a, b = max(c["start"], tp - 2.2), tp + 0.8
    return {"start": round(a, 2), "end": round(min(b, c["end"]), 2)}


def _teaser_no_speech(c, A):
    loud = np.asarray(A["loud_z"]) + 2 * np.asarray(A["laugh"])
    i0, i1 = int((c["start"] + 0.3 * c["duration"]) / HOP), int(c["end"] / HOP)
    if i1 - i0 < 10:
        return None
    pk = (i0 + int(np.argmax(loud[i0:i1]))) * HOP
    return {"start": round(max(c["start"], pk - 2.0), 2), "end": round(min(c["end"], pk + 1.0), 2)}
