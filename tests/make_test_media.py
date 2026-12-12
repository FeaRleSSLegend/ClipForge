"""Build a synthetic 'podcast' test video: espeak speech, laughter bursts,
a face that moves around a 16:9 frame, and hard scene cuts.
Also writes ground truth (where the laughs are) for checking the detector."""
import ctypes, json, subprocess, sys, wave
import numpy as np
import cv2
import espeakng_loader as el
from skimage import data

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/test_podcast.mp4"
SR = 22050

lib = ctypes.cdll.LoadLibrary(el.get_library_path())
CB = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p)
_buf = []
@CB
def _cb(wav, n, events):
    if n > 0:
        _buf.append(np.ctypeslib.as_array(wav, shape=(n,)).copy())
    return 0
lib.espeak_Initialize.restype = ctypes.c_int
sr = lib.espeak_Initialize(0x02, 0, el.get_data_path().encode(), 0)  # synchronous
lib.espeak_SetSynthCallback(_cb)
lib.espeak_SetVoiceByName(b"en-us")

def say(text, rate=165, pitch=50):
    _buf.clear()
    lib.espeak_SetParameter(1, rate, 0)   # espeakRATE
    lib.espeak_SetParameter(3, pitch, 0)  # espeakPITCH
    b = text.encode()
    lib.espeak_Synth(b, len(b) + 1, 0, 0, 0, 0, None, None)
    return np.concatenate(_buf).astype(np.float32) / 32768 if _buf else np.zeros(1, np.float32)

rng = np.random.default_rng(7)
def laugh(dur=2.5, loud=0.5):
    """Crowd-ish laughter: noisy voiced bursts modulated at ~5 Hz."""
    n = int(dur * SR); t = np.arange(n) / SR
    out = np.zeros(n, np.float32)
    for k in range(6):  # several 'people'
        f0 = rng.uniform(180, 420); rate = rng.uniform(4, 6.5); ph = rng.uniform(0, 6.28)
        env = np.clip(np.sin(2 * np.pi * rate * t + ph), 0, None) ** 2
        env *= np.clip(1 - t / dur, 0, 1) ** 0.5
        voiced = np.sign(np.sin(2 * np.pi * f0 * t)) * 0.3 + rng.normal(0, 0.5, n)
        out += (env * voiced).astype(np.float32)
    b = np.ones(30) / 30
    out = out - np.convolve(out, b, "same") * 0.7
    return loud * out / (np.abs(out).max() + 1e-6)

def silence(d): return np.zeros(int(d * SR), np.float32)

# script: (text, pitch, laugh_after)
script = [
    ("Welcome back to the show. Today we are talking about productivity and work.", 45, 0),
    ("So I was reading some articles this week about schedules and planning.", 45, 0),
    ("The plan was to cover three topics, and then take some questions at the end.", 45, 0),
    ("Why do ninety percent of people quit the gym in the first month?", 60, 0),
    ("Nobody tells you this, but the secret is that motivation is a lie.", 62, 0),
    ("You do not need motivation. You need a system that works when you are tired.", 58, 0),
    ("I once set seven alarms and slept through every single one of them.", 60, 1),
    ("My neighbor called the police because he thought I was dead!", 70, 1),
    ("Anyway, that is the first point. Moving on to the next part of the agenda.", 45, 0),
    ("We should also mention the sponsor of this episode, which sells software.", 44, 0),
    ("The software has many features and there are several pricing tiers available.", 44, 0),
    ("Here is the biggest mistake I see people make with money every single day.", 62, 0),
    ("They try to save what is left after spending, instead of spending what is left after saving.", 60, 0),
    ("That one change made me ten thousand dollars richer in a single year!", 66, 0),
    ("My accountant literally cried. Not because she was happy, she wanted my job!", 70, 1),
    ("Okay, so let us talk about the schedule for next week and a few updates.", 45, 0),
    ("There will be a meeting on Tuesday, and another one on Thursday afternoon.", 44, 0),
    ("Stop scrolling for a second. This is the truth about success that no one shares.", 64, 0),
    ("Success is boring. It is the same small thing, done every day, for years.", 60, 0),
    ("And that is crazy, because everyone wants the shortcut, and there is no shortcut!", 66, 0),
    ("Thanks for listening. See you next week, and remember to subscribe.", 45, 0),
]

audio, truth_laughs, lines = [], [], []
t = 0.0
for text, pitch, lf in script:
    seg = say(text, pitch=pitch)
    if sr != SR:  # resample if espeak runs at a different rate
        seg = np.interp(np.linspace(0, len(seg), int(len(seg) * SR / sr)), np.arange(len(seg)), seg).astype(np.float32)
    seg *= (1.4 if pitch >= 60 else 0.9)
    lines.append({"text": text, "start": t, "end": t + len(seg) / SR})
    audio.append(seg); t += len(seg) / SR
    if lf:
        L = laugh(rng.uniform(2.2, 3.2)); truth_laughs.append([t, t + len(L) / SR]); audio.append(L); t += len(L) / SR
    gap = silence(rng.uniform(0.35, 0.7)); audio.append(gap); t += len(gap) / SR

wav = np.concatenate(audio)
wav = wav / (np.abs(wav).max() + 1e-6) * 0.85
wav += rng.normal(0, 0.003, len(wav)).astype(np.float32)
pcm = (wav * 32767).astype(np.int16)
with wave.open("/tmp/test_audio.wav", "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())
dur = len(wav) / SR

# video: 1280x720 @ 25fps, astronaut face drifting; scene cuts change background + position
W, H, FPS = 1280, 720, 25
face = cv2.cvtColor(data.astronaut(), cv2.COLOR_RGB2BGR)
face = cv2.resize(face, (380, 380))
cuts = [0] + sorted(rng.uniform(5, dur - 5, 7).tolist()) + [dur]
bgs = [(40, 30, 25), (60, 60, 90), (30, 70, 40), (80, 50, 30), (35, 35, 35), (90, 80, 60), (20, 40, 80), (70, 30, 60)]
proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
                         "-r", str(FPS), "-i", "-", "-i", "/tmp/test_audio.wav", "-c:v", "libx264", "-preset", "veryfast",
                         "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", OUT], stdin=subprocess.PIPE)
for i in range(int(dur * FPS)):
    ts = i / FPS
    si = max(k for k in range(len(cuts) - 1) if cuts[k] <= ts)
    frame = np.zeros((H, W, 3), np.uint8); frame[:] = bgs[si % len(bgs)]
    cv2.rectangle(frame, (60, 60), (W - 60, H - 60), tuple(min(255, c + 30) for c in bgs[si % len(bgs)]), 6)
    base_x = [200, 700, 450, 820, 300, 600, 150, 750][si % 8]
    x = int(base_x + 60 * np.sin(ts * 0.6)); y = int(170 + 20 * np.sin(ts * 0.9))
    frame[y:y + 380, x:x + 380] = face
    proc.stdin.write(frame.tobytes())
proc.stdin.close(); proc.wait()
json.dump({"duration": dur, "laughs": truth_laughs, "lines": lines, "cuts": cuts[1:-1]}, open(OUT + ".truth.json", "w"), indent=1)
print("wrote", OUT, f"{dur:.1f}s", "laughs:", [[round(a, 1), round(b, 1)] for a, b in truth_laughs])
