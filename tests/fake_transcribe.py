"""Test-only stand-in for Whisper (whose model can't be downloaded in this sandbox).
Force-aligns the known script with pocketsphinx to get real word timestamps, and writes
the exact JSON shape engine.transcribe produces."""
import json, sys, wave, re
import numpy as np
from pocketsphinx import Decoder

video, truth_path, out = sys.argv[1], sys.argv[2], sys.argv[3]
truth = json.load(open(truth_path))
w = wave.open("/tmp/test_audio.wav"); sr = w.getframerate()
pcm = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32)
pcm16 = np.interp(np.arange(0, len(pcm), sr / 16000), np.arange(len(pcm)), pcm).astype(np.int16)

dec = Decoder(samprate=16000, bestpath=False)
segments = []
for ln in truth["lines"]:
    a, b = int(ln["start"] * 16000), int(ln["end"] * 16000)
    toks = ln["text"].split()
    clean = [re.sub(r"[^a-z']", "", t.lower()) for t in toks]
    words = []
    try:
        dec.set_align_text(" ".join(c for c in clean if c))
        dec.start_utt(); dec.process_raw(pcm16[a:b].tobytes(), full_utt=True); dec.end_utt()
        segs = [s for s in dec.seg() if s.word not in ("<s>", "</s>", "<sil>", "(NULL)")]
    except Exception as e:
        segs = []
    ci = [i for i, c in enumerate(clean) if c]
    if len(segs) == len(ci):
        for k, s in zip(ci, segs):
            words.append({"start": round(ln["start"] + s.start_frame / 100, 2), "end": round(ln["start"] + (s.end_frame + 1) / 100, 2),
                          "word": " " + toks[k], "probability": 0.9})
    else:  # fallback: spread evenly
        d = (ln["end"] - ln["start"]) / len(toks)
        for k, t in enumerate(toks):
            words.append({"start": round(ln["start"] + k * d, 2), "end": round(ln["start"] + (k + 1) * d, 2), "word": " " + t, "probability": 0.8})
    segments.append({"start": words[0]["start"], "end": words[-1]["end"], "text": " " + ln["text"], "words": words})
json.dump({"language": "en", "duration": truth["duration"], "segments": segments, "engine": "test-align"}, open(out, "w"))
print("aligned", sum(len(s["words"]) for s in segments), "words; sample:", segments[3]["words"][:4])
