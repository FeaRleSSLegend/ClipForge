"""Audio signals on a 10 Hz grid: loudness, excitement, and laughter/applause.

Laughter comes from up to three sources, combined:
  1. YAMNet (AudioSet classifier, via MediaPipe) - 'Laughter', 'Giggle', 'Chuckle', 'Belly laugh',
     'Applause', 'Cheering'. Downloaded once (~4 MB) on first use. Best signal.
  2. Transcript tags - Whisper often writes [Laughter] / (laughs) / "haha".
  3. Acoustic heuristic - energetic non-speech regions with rhythmic 3.5-7.5 Hz bursts and a
     breathy (noisy) spectrum. Always available, offline.
"""
from __future__ import annotations

import re
import urllib.request
from pathlib import Path

import numpy as np

from .util import load_audio, robust_z, smooth

HOP = 0.1  # seconds per feature frame
SR = 16000
YAMNET_URL = "https://storage.googleapis.com/mediapipe-models/audio_classifier/yamnet/float32/1/yamnet.tflite"
LAUGH_CLASSES = {"laughter", "baby laughter", "giggle", "snicker", "belly laugh", "chuckle, chortle"}
CROWD_CLASSES = {"applause", "cheering", "crowd", "clapping"}
EXCITE_CLASSES = {"screaming", "shout", "yell", "battle cry", "children shouting"}
MUSIC_CLASSES = {"music", "singing", "choir", "song", "gospel music", "christian music", "musical instrument",
                 "piano", "organ", "drum kit", "electric guitar", "pop music", "soul music"}
LAUGH_WORDS = re.compile(r"\b(ha(ha)+|laugh(s|ing|ter)?|lol|lmao|hehe+)\b", re.I)


def frame_rms_db(y: np.ndarray, hop: float = HOP) -> np.ndarray:
    n = int(SR * hop)
    m = len(y) // n
    if m == 0:
        return np.zeros(0)
    fr = y[: m * n].reshape(m, n)
    rms = np.sqrt((fr ** 2).mean(axis=1) + 1e-10)
    return 20 * np.log10(rms + 1e-10)


def heuristic_laughter(y: np.ndarray, speech_mask: np.ndarray) -> np.ndarray:
    """0..1 laughter likelihood per HOP frame. speech_mask: True where a transcribed word is spoken."""
    n_frames = len(y) // int(SR * HOP)
    out = np.zeros(n_frames)
    if n_frames < 20:
        return out
    # 10 ms envelope
    e_hop = int(SR * 0.01)
    m = len(y) // e_hop
    env = np.sqrt((y[: m * e_hop].reshape(m, e_hop) ** 2).mean(axis=1) + 1e-10)
    env_db = 20 * np.log10(env + 1e-10)
    loud_ref = np.percentile(env_db, 90)
    # spectral flatness per 32 ms frame (breathiness)
    win = 512
    hop2 = 160  # 10 ms
    k = (len(y) - win) // hop2
    if k <= 0:
        return out
    # chunked so a 2-hour file needs ~100 MB instead of ~10 GB
    hann = np.hanning(win).astype(np.float32)
    flat = np.empty(k, np.float32)
    step_n = 3000  # 30 s of 10 ms frames per chunk
    for c0 in range(0, k, step_n):
        c1 = min(k, c0 + step_n)
        idx = np.arange(win)[None, :] + hop2 * np.arange(c0, c1)[:, None]
        spec = np.abs(np.fft.rfft(y[idx].astype(np.float32) * hann, axis=1)) + 1e-8
        band = spec[:, 8:200]  # ~250 Hz .. 6 kHz
        flat[c0:c1] = np.exp(np.log(band).mean(axis=1)) / band.mean(axis=1)
    flat = np.pad(flat, (0, max(0, m - len(flat))), mode="edge")[:m]

    W = 150  # 1.5 s window on the 10 ms envelope
    step = 10
    freqs = np.fft.rfftfreq(W, d=0.01)
    lo = (freqs >= 3.5) & (freqs <= 7.5)
    ref = (freqs >= 1.0) & (freqs <= 15)
    for s in range(0, m - W, step):
        seg = env[s: s + W]
        seg_db = env_db[s: s + W]
        if seg_db.max() < loud_ref - 18:
            continue
        x = seg - seg.mean()
        ms = np.abs(np.fft.rfft(x * np.hanning(W))) ** 2
        peaky = ms[lo].max() / (ms[ref].sum() + 1e-12)  # sharp rhythmic peak
        burst = (seg_db > seg_db.max() - 10).mean()     # fraction of active bursts
        fl = flat[s: s + W].mean()
        score = 0.0
        score += np.clip((peaky - 0.12) / 0.25, 0, 1) * 0.45
        score += np.clip((fl - 0.12) / 0.25, 0, 1) * 0.35
        score += (0.2 if 0.25 < burst < 0.8 else 0.0)
        c = (s + W // 2) // 10
        a, b = max(0, c - 7), min(n_frames, c + 8)
        out[a:b] = np.maximum(out[a:b], score)
    # laughter rarely overlaps clearly transcribed words; damp heavily inside speech
    sm = speech_mask[:n_frames] if len(speech_mask) >= n_frames else np.pad(speech_mask, (0, n_frames - len(speech_mask)))
    out = np.where(sm, out * 0.25, out)
    out = smooth(out, 5)
    return np.clip(out, 0, 1)


def _yamnet_model(cache_dir: Path) -> Path | None:
    p = cache_dir / "yamnet.tflite"
    if p.exists() and p.stat().st_size > 1_000_000:
        return p
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(YAMNET_URL, str(p) + ".part")
        Path(str(p) + ".part").replace(p)
        return p
    except Exception:
        return None


def yamnet_events(y: np.ndarray, cache_dir: Path, progress=lambda p, m="": None) -> dict | None:
    """Per-HOP-frame probabilities for laugh / crowd / excite from YAMNet. None if unavailable."""
    try:
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import audio as mp_audio
        from mediapipe.tasks.python.components import containers
    except Exception:
        return None
    model = _yamnet_model(cache_dir)
    if model is None:
        return None
    try:
        opts = mp_audio.AudioClassifierOptions(
            base_options=mp_python.BaseOptions(model_asset_path=str(model)),
            running_mode=mp_audio.RunningMode.AUDIO_CLIPS,
            max_results=40,
        )
        clf = mp_audio.AudioClassifier.create_from_options(opts)
    except Exception:
        return None
    n_frames = len(y) // int(SR * HOP)
    res = {k: np.zeros(n_frames) for k in ("laugh", "crowd", "excite", "music")}
    chunk = SR * 60
    for off in range(0, len(y), chunk):
        piece = y[off: off + chunk]
        if len(piece) < SR:
            break
        try:
            data = containers.AudioData.create_from_array(piece.astype(np.float32), SR)
            results = clf.classify(data)
        except Exception:
            return None
        for r in results:
            t0 = off / SR + (r.timestamp_ms or 0) / 1000.0
            scores = {"laugh": 0.0, "crowd": 0.0, "excite": 0.0, "music": 0.0}
            for c in r.classifications[0].categories:
                name = (c.category_name or "").lower()
                if name in LAUGH_CLASSES:
                    scores["laugh"] = max(scores["laugh"], c.score)
                elif name in CROWD_CLASSES:
                    scores["crowd"] = max(scores["crowd"], c.score)
                elif name in EXCITE_CLASSES:
                    scores["excite"] = max(scores["excite"], c.score)
                if name in MUSIC_CLASSES:
                    scores["music"] = max(scores["music"], c.score)
            a = int(t0 / HOP)
            b = min(n_frames, a + int(0.975 / HOP))
            for k, v in scores.items():
                if a < n_frames:
                    res[k][a:b] = np.maximum(res[k][a:b], v)
        progress(min(0.99, (off + chunk) / len(y)), "Listening for laughter")
    try:
        clf.close()
    except Exception:
        pass
    # YAMNet scores are calibrated low; rescale so ~0.3 -> strong
    for k in res:
        res[k] = np.clip(smooth(res[k], 3) / (0.5 if k == "music" else 0.35), 0, 1)
    return res


def analyze(path: str, words: list[dict], cache_dir: Path, duration: float, use_yamnet: bool = True,
            progress=lambda p, m="": None) -> dict:
    progress(0.0, "Reading audio")
    y = load_audio(path, SR)
    n = max(1, int(round(duration / HOP)))
    db = frame_rms_db(y)
    db = np.pad(db, (0, max(0, n - len(db))), constant_values=-100)[:n]

    speech = np.zeros(n, bool)
    for w in words:
        speech[int(w["start"] / HOP): int(np.ceil(w["end"] / HOP))] = True

    voiced = db > (np.percentile(db, 95) - 35)
    ref = db[speech & voiced] if (speech & voiced).sum() > 50 else db[voiced] if voiced.sum() > 50 else db
    loud_z = robust_z(smooth(db, 5), ref)

    progress(0.2, "Detecting laughter")
    heur = heuristic_laughter(y, speech)
    heur = np.pad(heur, (0, max(0, n - len(heur))))[:n]

    tag = np.zeros(n)
    for w in words:
        if LAUGH_WORDS.search(w["text"]):
            a = int(w["start"] / HOP)
            tag[max(0, a - 5): a + 20] = 1.0

    ym = yamnet_events(y, cache_dir, lambda p, m: progress(0.3 + 0.65 * p, m)) if use_yamnet else None

    def fit(a):  # every signal on the same n-frame grid (audio track length can differ from container duration)
        a = np.asarray(a, float)
        return np.pad(a, (0, max(0, n - len(a))))[:n]

    heur, tag = fit(heur), fit(tag)
    if ym is not None:
        ym = {k: fit(v) for k, v in ym.items()}
    if ym is not None:
        laugh = np.maximum.reduce([ym["laugh"], 0.6 * ym["crowd"], 0.5 * heur, tag])
        excite = ym["excite"]
        music = ym["music"]
        src = "yamnet+heuristic"
    else:
        laugh = np.maximum(heur, tag)
        excite = np.zeros(n)
        music = np.zeros(n)
        src = "heuristic"
    progress(1.0, "Audio analysed")
    return {
        "hop": HOP,
        "loud_z": np.round(loud_z, 3).tolist(),
        "db": np.round(db, 2).tolist(),
        "laugh": np.round(laugh, 3).tolist(),
        "excite": np.round(excite, 3).tolist(),
        "music": np.round(music, 3).tolist(),
        "speech": speech.astype(int).tolist(),
        "laugh_source": src,
    }


def laugh_events(laugh: np.ndarray, thr: float = 0.45, min_len: float = 1.0) -> list[tuple[float, float, float]]:
    """Contiguous regions above thr -> (start, end, peak)."""
    ev = []
    on = laugh > thr
    i = 0
    while i < len(on):
        if on[i]:
            j = i
            while j < len(on) and on[j]:
                j += 1
            if (j - i) * HOP >= min_len:
                ev.append((i * HOP, j * HOP, float(laugh[i:j].max())))
            i = j
        else:
            i += 1
    return ev
