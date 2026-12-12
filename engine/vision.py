"""Visual analysis: scene cuts (whole video) and subject tracking (per clip) for smart reframing."""
from __future__ import annotations

import urllib.request
from pathlib import Path

import cv2
import numpy as np

from .util import ffmpeg_bin, popen



def _frames(path: str, start: float, dur: float | None, fps: float, width: int, gray: bool = False):
    """Yield (t, frame) decoded at a low fps / width."""
    import subprocess

    cmd = [ffmpeg_bin(), "-nostdin", "-v", "error"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", path]
    if dur:
        cmd += ["-t", f"{dur:.3f}"]
    # probe size after scale: use -2 to keep even height; read the header via a fixed height calc
    cap = cv2.VideoCapture(path)
    sw, sh = cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 16, cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 9
    cap.release()
    h = int(round(width * sh / sw / 2) * 2) or 2
    pix = "gray" if gray else "bgr24"
    ch = 1 if gray else 3
    cmd += ["-an", "-vf", f"fps={fps},scale={width}:{h}", "-f", "rawvideo", "-pix_fmt", pix, "-"]
    p = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size = width * h * ch
    i = 0
    try:
        while True:
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            fr = np.frombuffer(buf, np.uint8).reshape(h, width, ch) if ch == 3 else np.frombuffer(buf, np.uint8).reshape(h, width)
            yield start + i / fps, fr
            i += 1
    finally:
        p.stdout.close()
        p.kill()
        p.wait()


def detect_scenes(path: str, duration: float, progress=lambda p, m="": None, fps: float = 4.0) -> list[float]:
    """Hard cut timestamps."""
    prev_h, prev_f = None, None
    diffs, times = [], []
    for t, f in _frames(path, 0, None, fps, 160, gray=True):
        h = cv2.calcHist([f], [0], None, [32], [0, 256]).ravel()
        h /= h.sum() + 1e-6
        if prev_h is not None:
            hd = 0.5 * np.abs(h - prev_h).sum()
            pd = np.abs(f.astype(np.int16) - prev_f).mean() / 255.0
            diffs.append(0.6 * hd + 0.4 * pd * 3)
            times.append(t)
        prev_h, prev_f = h, f.astype(np.int16)
        if len(times) % 200 == 0 and duration:
            progress(min(0.99, t / duration), "Finding scene cuts")
    if not diffs:
        return []
    d = np.array(diffs)
    med = np.median(d)
    cuts = []
    for i, v in enumerate(d):
        lo, hi = max(0, i - 8), min(len(d), i + 9)
        local = np.median(d[lo:hi])
        if v > 0.25 and v > 3 * local + 0.05 and v > 2 * med:
            if not cuts or times[i] - cuts[-1] > 0.6:
                cuts.append(round(times[i] - 0.05, 2))
    progress(1.0, f"{len(cuts)} scene cuts")
    return cuts


YUNET_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
             "face_detection_yunet_2023mar.onnx")


class FaceDetector:
    """YuNet (OpenCV's modern CNN face detector, ~230 KB, works on small/side faces) when available,
    otherwise OpenCV Haar cascades on an upscaled frame."""

    def __init__(self, cache_dir: Path):
        self.kind = "none"
        self.yn = None
        try:
            model = cache_dir / "face_detection_yunet_2023mar.onnx"
            if not model.exists() or model.stat().st_size < 100_000:
                cache_dir.mkdir(parents=True, exist_ok=True)
                urllib.request.urlretrieve(YUNET_URL, str(model) + ".part")
                if Path(str(model) + ".part").stat().st_size < 100_000:
                    raise RuntimeError("bad download")
                Path(str(model) + ".part").replace(model)
            self.yn = cv2.FaceDetectorYN.create(str(model), "", (320, 320), 0.6, 0.3, 5000)
            self.kind = "yunet"
        except Exception:
            self.yn = None
        if self.yn is None:
            base = getattr(cv2, "data", None)
            d = Path(base.haarcascades) if base else Path(".")
            self.cas = []
            if hasattr(cv2, "CascadeClassifier"):
                for f in ("haarcascade_frontalface_default.xml",):
                    c = cv2.CascadeClassifier(str(d / f))
                    if not c.empty():
                        self.cas.append(c)
            self.kind = "haar" if self.cas else "none"

    def detect(self, bgr: np.ndarray) -> list[tuple[float, float, float, float]]:
        """Normalized boxes (x, y, w, h)."""
        H, W = bgr.shape[:2]
        out = []
        if self.yn is not None:
            try:
                self.yn.setInputSize((W, H))
                _, faces = self.yn.detect(bgr)
                if faces is not None:
                    for f in faces:
                        x, y, w, h = f[:4]
                        if w > 6 and h > 6:
                            out.append((max(0, x) / W, max(0, y) / H, w / W, h / H))
                return out
            except Exception:
                return out
        if not self.cas:
            return out
        up = cv2.resize(bgr, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_LINEAR)
        g = cv2.createCLAHE(2.0, (8, 8)).apply(cv2.cvtColor(up, cv2.COLOR_BGR2GRAY))
        uh, uw = g.shape
        ms = max(20, int(uh * 0.035))
        for c in self.cas:
            for (x, y, w, h) in c.detectMultiScale(g, 1.08, 3, minSize=(ms, ms)):
                out.append((x / uw, y / uh, w / uw, h / uh))
        # merge duplicates from the two cascades
        merged = []
        for b in sorted(out, key=lambda b: -b[2] * b[3]):
            cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
            if all(abs(cx - (m[0] + m[2] / 2)) > m[2] * 0.5 or abs(cy - (m[1] + m[3] / 2)) > m[3] * 0.5 for m in merged):
                merged.append(b)
        return merged


def text_amount(bgr: np.ndarray) -> int:
    """Count letter-shaped blobs that sit in rows (text lines). Slides / scripture / screenshots of posts
    score in the dozens to hundreds; camera shots score near zero."""
    H, W = bgr.shape[:2]
    g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    pts = []
    for inv in (False, True):
        x = 255 - g if inv else g
        th = cv2.adaptiveThreshold(x, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 31, -25)
        n, _, st, cen = cv2.connectedComponentsWithStats(th, connectivity=8)
        for i in range(1, n):
            x0, y0, w, h, a = st[i]
            if H * 0.018 <= h <= H * 0.09 and w >= 2 and 0.08 <= w / h <= 1.6 and 0.12 <= a / (w * h) <= 0.85:
                pts.append((cen[i][0], cen[i][1], h))
    if not pts:
        return 0
    P = np.array(pts, float)
    keep = 0
    for cx, cy, h in P:
        same = (np.abs(P[:, 1] - cy) < h * 0.35) & (np.abs(P[:, 0] - cx) < h * 2.2) & (np.abs(P[:, 2] - h) < h * 0.45)
        if same.sum() >= 3:
            keep += 1
    return keep


TEXT_SHOT = 35       # letter-blobs per frame above which a shot is treated as text/graphics
TRACK_VERSION = 8
OUT_ASPECT = 9 / 16  # camera paths are planned for the tightest (phone) crop


def _mouth(g, box):
    """Small normalized crop of the mouth area (lower-middle of the face box) for lip-motion analysis."""
    H, W = g.shape
    x, y, w, h = box
    x0, x1 = int((x + 0.22 * w) * W), int((x + 0.78 * w) * W)
    y0, y1 = int((y + 0.58 * h) * H), int((y + 0.98 * h) * H)
    if x1 - x0 < 3 or y1 - y0 < 3 or x0 < 0 or y0 < 0 or x1 > W or y1 > H:
        return None
    m = cv2.resize(g[y0:y1, x0:x1], (24, 14), interpolation=cv2.INTER_AREA).astype(np.float32)
    return (m - m.mean()) / (m.std() + 8.0)


def _inset_candidates(g):
    """Picture-in-picture panels (e.g. the clip a reaction channel is watching): two long vertical borders."""
    H, W = g.shape
    gx = np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3))
    strong = gx > 60
    cols = np.zeros(W, int)
    spans = {}
    for x in range(2, W - 2):
        col = strong[:, x - 1:x + 2].any(axis=1)
        # longest vertical run in this column
        d = np.diff(np.concatenate([[0], col.astype(np.int8), [0]]))
        starts, ends = np.where(d == 1)[0], np.where(d == -1)[0]
        if len(starts):
            k = int(np.argmax(ends - starts))
            cols[x] = ends[k] - starts[k]
            spans[x] = (starts[k], ends[k])
    lines = []
    for x in range(W):
        if cols[x] > 0.45 * H:
            if lines and x - lines[-1][0] <= 3:
                if cols[x] > cols[lines[-1][0]]:
                    lines[-1] = (x, spans[x])
            else:
                lines.append((x, spans[x]))
    gy = np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)) > 60

    def border(yy, xa, xb):  # a horizontal edge running between the two sides at row yy?
        if yy < 2 or yy > H - 3:
            return None  # off-frame: can't tell
        band = gy[max(0, yy - 6): yy + 7, xa:xb + 1].any(axis=0)
        return bool(band.mean() > 0.6)

    out = []
    for i in range(len(lines)):
        for j in range(i + 1, len(lines)):
            (xa, (a0, a1)), (xb, (b0, b1)) = lines[i], lines[j]
            w = (xb - xa) / W
            overlap = (min(a1, b1) - max(a0, b0)) / H
            if 0.12 < w < 0.65 and overlap > 0.4:
                y0, y1 = min(a0, b0), max(a1, b1)
                top, bot = border(y0, xa, xb), border(y1 - 1, xa, xb)
                # a real panel has a top or bottom border; two unrelated vertical lines don't
                if top is True or bot is True:
                    out.append((xa / W, y0 / H, w, (y1 - y0) / H))
    return out


def _cam_borders(g, face):
    """Edges of the box around a face (a webcam overlay has hard borders): (L, R, T, B) normalized, None = not found."""
    H, W = g.shape
    x, y, w, h = face
    fx0, fx1, fy0, fy1 = int(x * W), int((x + w) * W), int(y * H), int((y + h) * H)
    fw, fh = max(2, fx1 - fx0), max(2, fy1 - fy0)
    gx = np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)) > 40
    gy = np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)) > 40
    ys = slice(max(0, fy0 - fh), min(H, fy1 + fh))
    xs = slice(max(0, fx0 - fw), min(W, fx1 + fw))

    def sx(rng):
        for xx in rng:
            if gx[ys, max(0, xx - 1):xx + 2].any(axis=1).mean() > 0.7:
                return xx / W
        return None

    def sy(rng):
        for yy in rng:
            if gy[max(0, yy - 1):yy + 2, xs].any(axis=0).mean() > 0.7:
                return yy / H
        return None

    L = sx(range(fx0 - 3, max(0, fx0 - int(2.5 * fw)) - 1, -1))
    R = sx(range(fx1 + 3, min(W, fx1 + int(2.5 * fw))))
    T = sy(range(fy0 - 3, max(0, fy0 - int(2 * fh)) - 1, -1))
    B = sy(range(fy1 + 3, min(H, fy1 + int(2.6 * fh))))
    # Overlays (an avatar, a chat bubble) often sit across the bottom of the webcam box and break its bottom line.
    # The side borders still run down to the real bottom: follow them.
    ends = []
    for side in (L, R):
        if side is None:
            continue
        col = gx[:, max(0, int(side * W) - 2):int(side * W) + 3].any(axis=1)
        yy, gap = fy0, 0
        while yy + 1 < H and gap <= 4:
            yy += 1
            gap = 0 if col[yy] else gap + 1
        ends.append((yy - gap) / H)
    if ends and max(ends) > (fy1 + 0.3 * fh) / H:
        B = max(ends)
    # A frame border is one flat colour from top to bottom; a curtain or window edge isn't. If a side we found
    # isn't flat, keep looking outwards for a line that is.
    if T is not None:
        y_a, y_b = int(T * H) + 4, int((B if B is not None else min(1.0, y + 2.6 * h)) * H) - 4
        if y_b - y_a > 10:
            def flat(xx):
                best = 0.0
                for c in range(max(0, xx - 1), min(W, xx + 2)):
                    col = g[y_a:y_b, c].astype(np.float32)
                    best = max(best, float((np.abs(col - np.median(col)) < 20).mean()))
                return best

            def line(xx):
                return flat(xx) >= 0.65 and gx[y_a:y_b, max(0, xx - 1):xx + 2].any(axis=1).mean() > 0.6

            if R is not None and not line(int(R * W)):
                R = next((xx / W for xx in range(int(R * W) + 1, W - 1) if line(xx)), R)
            if L is not None and not line(int(L * W)):
                L = next((xx / W for xx in range(int(L * W) - 1, 0, -1) if line(xx)), L)
    return (L, R, T, B)


def _hist(fr):
    g = cv2.cvtColor(cv2.resize(fr, (64, 36), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    h = cv2.calcHist([g], [0], None, [32], [0, 256]).ravel()
    return h / (h.sum() + 1e-6)


def track_subject(path: str, ranges: list[tuple[float, float]], scene_cuts: list[float], cache_dir: Path,
                  sample_fps: float | None = None, profile: str = "general", words: list[dict] | None = None):
    """For each source range, a camera plan {"shots": [...]}: each shot has a mode ('crop' = follow the
    subject, 'fit' = show the whole frame) and a smooth camera path. Shots are found from hard cuts and from
    changes between camera footage and text/graphics, measured on the sampled frames themselves."""
    det = FaceDetector(cache_dir)
    fps = sample_fps or (8.0 if det.kind == "yunet" else 5.0)
    out = []
    for (a, b) in ranges:
        samples = []
        src_aspect = 16 / 9
        for t, fr in _frames(path, a, b - a, fps, 640):
            _gray_keep = len(samples) % 4 == 0
            src_aspect = fr.shape[1] / fr.shape[0]
            boxes = det.detect(fr)
            g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
            samples.append({"t": t, "boxes": boxes, "text": text_amount(fr), "hist": _hist(fr),
                            "thumb": cv2.resize(g, (160, 90), interpolation=cv2.INTER_AREA),
                            "mouths": [_mouth(g, b) for b in boxes],
                            "gray": g if _gray_keep else None,
                            "insets": _inset_candidates(g) if profile != "gaming" else []})
        if words:  # is someone speaking at this sample? (the transcript doesn't contain laughter)
            ws = [(w["start"], w["end"]) for w in words if w["end"] >= a - 1 and w["start"] <= b + 1]
            for sm in samples:
                sm["speech"] = any(ws0 - 0.08 <= sm["t"] <= ws1 + 0.08 for ws0, ws1 in ws)
        out.append(_plan(samples, fps, OUT_ASPECT / src_aspect, profile))
    return out, det.kind


def _gauss(x: np.ndarray, sigma: float) -> np.ndarray:
    if len(x) < 3 or sigma <= 0:
        return x
    r = int(3 * sigma) + 1
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    return np.convolve(np.pad(x, r, mode="edge"), k, mode="valid")


def _median(x: np.ndarray, n: int = 5) -> np.ndarray:
    if len(x) < n:
        return x
    p = n // 2
    xp = np.pad(x, p, mode="edge")
    return np.array([np.median(xp[i:i + n]) for i in range(len(x))])


def _boundaries(samples, fps):
    """Indices where a new shot starts: hard cuts (histogram jumps) and lasting text<->camera changes."""
    n = len(samples)
    d = np.zeros(n)
    for i in range(1, n):
        d[i] = 0.5 * np.abs(samples[i]["hist"] - samples[i - 1]["hist"]).sum()
    raw = []
    for i in range(1, n):
        local = np.median(d[max(1, i - 6): i + 7]) if n > 2 else 0
        if d[i] > 0.22 and d[i] > 3 * local + 0.04:
            raw.append(i)
    # a quick transition spans several samples: keep one cut per burst, at the biggest jump
    cuts = set()
    grp = []
    for i in raw + [10 ** 9]:
        if grp and i - grp[-1] > 2:
            cuts.add(grp[0])  # start of the transition (crossfades span several samples)
            grp = []
        grp.append(i)
    # text state, majority-smoothed so a flicker doesn't split a shot
    txt = np.array([s["text"] >= TEXT_SHOT for s in samples], float)
    k = max(1, int(fps * 0.4))
    txt_s = np.array([txt[max(0, i - k): i + k + 1].mean() >= 0.5 for i in range(n)])
    for i in range(1, n):
        if txt_s[i] != txt_s[i - 1] and not any(abs(i - c) <= k for c in cuts):
            cuts.add(i)  # dissolve between camera and slide: switch where the content changes
    return sorted(cuts)


def _subject_path(shot, fps, crop_frac):
    """AutoFlip-style: stationary when the subject stays inside the crop, otherwise smooth tracking."""
    live = {round(c[0], 3) for c in _face_clusters(shot, 0.15)}
    if live:  # drop faces that never move (posters, paintings, logos)
        shot = [{**s, "boxes": [b for b in s["boxes"] if any(abs(b[0] + b[2] / 2 - c) < 0.12 for c in live)]} for s in shot]
    pts = [(bx + bw / 2, bh, bw) for s in shot for (bx, by, bw, bh) in s["boxes"]]
    if not pts:
        return None
    xs = np.array([p[0] for p in pts])
    sz = np.array([p[1] for p in pts])
    best, best_w = None, -1
    for c in np.linspace(0.04, 0.96, 24):
        m = np.abs(xs - c) < 0.1
        w = sz[m].sum() * (m.sum() ** 0.5)
        if w > best_w:
            best_w, best = w, c
    sub = [(x, h, w) for (x, h, w) in pts if abs(x - best) < 0.15]
    ref_h = float(np.percentile([h for _, h, _ in sub], 70))
    face_w = float(np.median([w for _, _, w in sub]))
    cand = [[(bx + bw / 2, by + bh / 2) for (bx, by, bw, bh) in s["boxes"] if 0.55 * ref_h <= bh <= 1.8 * ref_h]
            for s in shot]
    hits = sum(1 for c in cand if any(abs(x - best) < 0.25 for x, _ in c))
    if hits < max(2, 0.2 * len(shot)):
        return None
    # robust rough path (size-weighted running median), then nearest detection to it
    k = int(fps)
    rough = np.full(len(shot), best, float)
    for i in range(len(shot)):
        vals = [x for j in range(max(0, i - k), min(len(shot), i + k + 1)) for (x, _) in cand[j]]
        if vals:
            rough[i] = float(np.median(vals))
        elif i:
            rough[i] = rough[i - 1]
    cx = np.full(len(shot), np.nan)
    cy = np.full(len(shot), np.nan)
    for i in range(len(shot)):
        near = [c for c in cand[i] if abs(c[0] - rough[i]) < 0.14]
        if near:
            cx[i], cy[i] = min(near, key=lambda c: abs(c[0] - rough[i]))
    idx = np.arange(len(shot))
    ok = ~np.isnan(cx)
    cx = np.interp(idx, idx[ok], cx[ok]) if ok.any() else rough
    cy_val = float(np.nanmedian(cy)) if ok.any() else 0.4
    x = _median(cx, 5)
    half = crop_frac / 2
    spread = float(np.percentile(x, 95) - np.percentile(x, 5))
    if spread + face_w < crop_frac * 0.6:
        cam = np.full(len(shot), (np.percentile(x, 95) + np.percentile(x, 5)) / 2)   # locked-off shot
        style = "still"
    else:
        cam = _gauss(x, 0.7 * fps)                     # slow, smooth follow
        margin = half * 0.55                           # keep the face well inside the frame
        for _ in range(4):
            cam = np.clip(cam, x - margin, x + margin)
            cam = _gauss(cam, 0.3 * fps)
        style = "track"
    cam = np.clip(cam, half, 1 - half)
    return cam, cy_val, style


def _alive(samples, box, thr: float = 1.5) -> bool:
    """Real people move (head, mouth, blinks, camera noise); posters, paintings and HUD icons don't."""
    th = [s["thumb"] for s in samples if s.get("thumb") is not None]
    if len(th) < 3:
        return True
    H, W = th[0].shape
    x, y, w, h = box
    x0, x1 = max(0, int(x * W)), min(W, int((x + w) * W) + 1)
    y0, y1 = max(0, int(y * H)), min(H, int((y + h) * H) + 1)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return True
    crops = [t[y0:y1, x0:x1].astype(np.float32) for t in th]
    return float(np.mean([np.abs(crops[i] - crops[i - 1]).mean() for i in range(1, len(crops))])) >= thr


def _face_clusters(shot, min_frac: float = 0.4):
    """Persistent faces in a shot: [(centre_x, presence_fraction, median_height)], biggest first."""
    pts = [(bx + bw / 2, bh) for s in shot for (bx, by, bw, bh) in s["boxes"]]
    if not pts:
        return []
    xs = np.array([p[0] for p in pts])
    out = []
    used = np.zeros(len(xs), bool)
    for _ in range(4):
        best, best_w = None, 0
        for c in np.linspace(0.03, 0.97, 48):
            m = (np.abs(xs - c) < 0.09) & ~used
            w = m.sum()
            if w > best_w:
                best_w, best = w, c
        if best is None or best_w == 0:
            break
        m = (np.abs(xs - best) < 0.12) & ~used
        used |= m
        cx = float(np.median(xs[m]))
        pres = sum(1 for s in shot if any(abs(bx + bw / 2 - cx) < 0.12 for (bx, by, bw, bh) in s["boxes"])) / len(shot)
        boxes = [b for s in shot for b in s["boxes"] if abs(b[0] + b[2] / 2 - cx) < 0.12]
        mb = tuple(float(np.median([b[k] for b in boxes])) for k in range(4)) if boxes else None
        if pres >= min_frac and (mb is None or _alive(shot, mb)):
            out.append((cx, pres, float(np.median([pts[i][1] for i in np.where(m)[0]]))))
    out.sort(key=lambda c: -c[2])
    return out


def _follow(shot, fps, centre, tol=0.12, crop_frac=0.3):
    """Smooth path (x, y, height) of the face that stays near `centre` through the shot."""
    n = len(shot)
    xs, ys, hs = np.full(n, np.nan), np.full(n, np.nan), np.full(n, np.nan)
    last = centre
    for i, s in enumerate(shot):
        c = [(bx + bw / 2, by + bh / 2, bh) for (bx, by, bw, bh) in s["boxes"] if abs(bx + bw / 2 - last) < tol]
        if c:
            xs[i], ys[i], hs[i] = min(c, key=lambda q: abs(q[0] - last))
            last = 0.7 * last + 0.3 * xs[i]
    idx = np.arange(n)
    ok = ~np.isnan(xs)
    if not ok.any():
        return None
    x = _gauss(_median(np.interp(idx, idx[ok], xs[ok]), 5), 0.6 * fps)
    if np.ptp(x) < crop_frac * 0.25:
        x[:] = float(np.median(x))   # still: lock the camera
    return x, float(np.nanmedian(ys)), float(np.nanmedian(hs))


def _find_inset(shot):
    """A picture-in-picture panel present for most of the shot -> [x, y, w, h] or None."""
    c = [r for sm in shot for r in sm.get("insets") or []]
    if len(c) < max(2, 0.4 * len(shot)):
        return None
    C = np.array(c)
    best, best_n = None, 0
    for r in C:
        m = (np.abs(C[:, 0] - r[0]) < 0.02) & (np.abs(C[:, 2] - r[2]) < 0.03)
        if m.sum() > best_n:
            best_n, best = m.sum(), np.median(C[m], axis=0)
    if best is None or best_n < 0.4 * len(shot):
        return None
    # a real panel is playing video; a framed poster on the wall is static (ignore faces in front of it)
    th = [sm["thumb"] for sm in shot if sm.get("thumb") is not None]
    if len(th) >= 3:
        Ht, Wt = th[0].shape
        x, y, w, h = best
        x0, x1, y0, y1 = int(x * Wt) + 1, int((x + w) * Wt) - 1, int(y * Ht) + 1, int((y + h) * Ht) - 1
        if x1 - x0 > 3 and y1 - y0 > 3:
            diffs = []
            for i in range(1, len(shot)):
                a, b = shot[i - 1].get("thumb"), shot[i].get("thumb")
                if a is None or b is None:
                    continue
                m = np.ones((Ht, Wt), bool)
                for (bx, by, bw, bh) in shot[i]["boxes"] + shot[i - 1]["boxes"]:
                    m[max(0, int((by - bh * 0.3) * Ht)):int((by + bh * 2.5) * Ht),
                      max(0, int((bx - bw * 0.6) * Wt)):int((bx + bw * 1.6) * Wt)] = False
                reg = m[y0:y1, x0:x1]
                if reg.mean() < 0.3:
                    continue
                d = np.abs(a[y0:y1, x0:x1].astype(np.float32) - b[y0:y1, x0:x1].astype(np.float32))[reg]
                diffs.append(float(d.mean()))
            if diffs and float(np.median(diffs)) < 1.2:
                return None
    return [round(float(v), 4) for v in best]


def _active_speaker(shot, centres, fps):
    """Who is talking, per sample: index into `centres`.
    Lip motion alone confuses laughing with talking, so when the transcript says words are being spoken we
    score each person by how much MORE their lips move during speech than during the gaps between words.
    Switches need a clear lead and are held for at least ~1.5 s, like a multi-camera edit."""
    n, k = len(shot), len(centres)
    mot = np.full((k, n), np.nan)
    prev = [None] * k
    for i, sm in enumerate(shot):
        for p, c in enumerate(centres):
            cand = [(abs(b[0] + b[2] / 2 - c), m) for b, m in zip(sm["boxes"], sm.get("mouths") or []) if m is not None]
            cand = [q for q in cand if q[0] < 0.12]
            cur = min(cand, key=lambda q: q[0])[1] if cand else None
            if cur is not None and prev[p] is not None:
                mot[p, i] = float(np.abs(cur - prev[p]).mean())
            prev[p] = cur
    for p in range(k):
        row = mot[p]
        ok = ~np.isnan(row)
        mot[p] = np.interp(np.arange(n), np.where(ok)[0], row[ok]) if ok.any() else 0.0
    speech = np.array([bool(sm.get("speech", True)) for sm in shot])
    has_words = any("speech" in sm for sm in shot)
    w = max(3, int(3.0 * fps))
    score = np.zeros((k, n))
    whole = []
    for p in range(k):  # whole-shot fallback ratio
        if has_words and speech.sum() >= 3 and (~speech).sum() >= 3:
            whole.append((mot[p][speech].mean() + 0.05) / (mot[p][~speech].mean() + 0.05))
        else:
            whole.append(mot[p].mean())
    for i in range(n):
        a, b = max(0, i - w), min(n, i + w + 1)
        sp = speech[a:b]
        for p in range(k):
            seg = mot[p, a:b]
            if has_words and sp.sum() >= 3 and (~sp).sum() >= 3:
                # talker: lips move MORE during words than between them; a laugher moves the same everywhere
                score[p, i] = (seg[sp].mean() + 0.05) / (seg[~sp].mean() + 0.05)
            else:
                score[p, i] = whole[p]
    act = np.zeros(n, int)
    cur = int(np.argmax(score[:, :max(1, int(fps))].mean(axis=1)))
    since = 0
    for i in range(n):
        lead = int(np.argmax(score[:, i]))
        talking = (not has_words) or speech[max(0, i - 2): i + 3].any()
        margin = 0.12 if has_words else 0.03
        if talking and lead != cur and score[lead, i] > score[cur, i] + margin and since >= int(1.5 * fps):
            cur, since = lead, 0
        act[i] = cur
        since += 1
    return act.tolist()


def _plan(samples: list[dict], fps: float, crop_frac: float, profile: str = "general") -> dict:
    """Pick a layout per shot:
       crop  - one subject, camera follows the face
       split - two people side by side: stacked panels (top = left person); `act` = who is talking
       react - a picture-in-picture clip (what a reaction channel is watching) on top, the talking host below
       stack - gameplay with a facecam: facecam panel on top, gameplay below
       game  - gameplay without a facecam: steady centre crop, always (no switching on scoreboards/menus)
       fit   - slides / scripture / screenshots / no subject: whole frame over a blurred copy"""
    if not samples:
        return {"shots": []}
    bnd = _boundaries(samples, fps)
    edges = [0] + bnd + [len(samples)]
    facecam = _find_facecam(samples) if profile == "gaming" else _find_facecam(samples, need_border=True)
    screen = None
    # a stream's webcam box sits near a side of the frame; a framed photo in the middle is just part of the picture
    near_edge = facecam is not None and min(facecam[0], 1 - (facecam[0] + facecam[2])) < 0.12
    if profile != "gaming" and near_edge and _content_beside(facecam)[2] < 1.0:
        screen = {"cam": facecam, "content": _content_beside(facecam)}
    shots = []
    for si in range(len(edges) - 1):
        i0, i1 = edges[si], edges[si + 1]
        shot = samples[i0:i1]
        if not shot:
            continue
        t0, t1 = shot[0]["t"], shot[-1]["t"]
        tp = samples[i0 - 1]["t"] if i0 > 0 else t0
        base = {"t0": round(t0, 3), "tp": round(tp, 3), "t1": round(t1, 3)}
        ts = [round(sm["t"], 3) for sm in shot]
        if profile == "gaming":
            if facecam is not None:
                shots.append({**base, "mode": "stack", "style": "facecam", "ts": [ts[0]], "cx": [0.5], "cy": 0.5,
                              "cam": facecam})
            else:
                shots.append({**base, "mode": "game", "style": "still", "ts": [ts[0]], "cx": [0.5], "cy": 0.5})
            continue
        if screen is not None:
            X, Y, Wc, Hc = screen["cam"]
            here = sum(1 for sm in shot if any(X <= b[0] + b[2] / 2 <= X + Wc and Y <= b[1] + b[3] / 2 <= Y + Hc
                                               for b in sm["boxes"])) / len(shot)
            if here >= 0.4:   # webcam beside the content: webcam on top, content (board / screen) below
                shots.append({**base, "mode": "screen", "style": "screen", "ts": [ts[0]], "cx": [0.5], "cy": 0.5,
                              "cam": screen["cam"], "content": screen["content"]})
                continue
        inset = _find_inset(shot)
        if inset is not None:
            ix, iy, iw, ih = inset
            # faces inside the panel belong to the clip being watched, not to the hosts
            shot = [{**sm, "boxes": [b for b in sm["boxes"] if not (ix - 0.01 < b[0] + b[2] / 2 < ix + iw + 0.01)],
                     "mouths": [m for b, m in zip(sm["boxes"], sm.get("mouths") or [None] * len(sm["boxes"]))
                                if not (ix - 0.01 < b[0] + b[2] / 2 < ix + iw + 0.01)]} for sm in shot]
            hosts = sorted(_face_clusters(shot, 0.3), key=lambda c: c[0])[:2]
            if hosts:
                paths = [_follow(shot, fps, h[0], crop_frac=crop_frac) for h in hosts]
                paths = [(h, p) for h, p in zip(hosts, paths) if p]
                if paths:
                    act = _active_speaker(shot, [h[0] for h, _ in paths], fps) if len(paths) > 1 else [0] * len(shot)
                    sh = {**base, "mode": "react", "style": "react", "ts": ts, "rect": inset, "act": act,
                          "cx": [round(float(v), 4) for v in paths[0][1][0]], "cy": round(paths[0][1][1], 4),
                          "fh": round(paths[0][1][2], 4)}
                    if len(paths) > 1:
                        sh.update({"cx2": [round(float(v), 4) for v in paths[1][1][0]], "cy2": round(paths[1][1][1], 4),
                                   "fh2": round(paths[1][1][2], 4)})
                    shots.append(sh)
                    continue
            shots.append({**base, "mode": "fit", "style": "fit", "ts": [ts[0]], "cx": [0.5], "cy": 0.5})
            continue
        text_med = float(np.median([sm["text"] for sm in shot]))
        if text_med >= TEXT_SHOT:
            shots.append({**base, "mode": "fit", "style": "fit", "ts": [ts[0]], "cx": [0.5], "cy": 0.5})
            continue
        cl = _face_clusters(shot, 0.4)
        two = None
        if len(cl) >= 2:
            a, b = cl[0], cl[1]
            together = sum(1 for sm in shot
                           if any(abs(bx + bw / 2 - a[0]) < 0.1 for (bx, by, bw, bh) in sm["boxes"])
                           and any(abs(bx + bw / 2 - b[0]) < 0.1 for (bx, by, bw, bh) in sm["boxes"])) / len(shot)
            inside = all(0.07 < c[0] < 0.93 for c in (a, b))  # a face cut off at the edge isn't a second subject
            if (together >= 0.4 and inside and abs(a[0] - b[0]) > max(0.2, crop_frac * 0.75)
                    and 0.45 < a[2] / max(1e-6, b[2]) < 2.2):
                two = sorted([a, b], key=lambda c: c[0])
        if two:
            k = max(1, int(fps * 0.5))
            both = np.array([float(any(abs(bx + bw / 2 - two[0][0]) < 0.14 for (bx, by, bw, bh) in sm["boxes"])
                                   and any(abs(bx + bw / 2 - two[1][0]) < 0.14 for (bx, by, bw, bh) in sm["boxes"]))
                             for sm in shot])
            both = np.array([both[max(0, i - k): i + k + 1].mean() >= 0.5 for i in range(len(shot))])
            runs, r0 = [], 0
            for i in range(1, len(shot) + 1):
                if i == len(shot) or both[i] != both[r0]:
                    runs.append((r0, i, bool(both[r0])))
                    r0 = i
            for (a0, a1, is_both) in runs:
                sub = shot[a0:a1]
                sb = {"t0": round(sub[0]["t"], 3), "tp": round(shot[a0 - 1]["t"] if a0 else tp, 3),
                      "t1": round(sub[-1]["t"], 3)}
                sts = [round(x["t"], 3) for x in sub]
                pa = _follow(sub, fps, two[0][0], crop_frac=crop_frac) if is_both else None
                pb = _follow(sub, fps, two[1][0], crop_frac=crop_frac) if is_both else None
                if pa and pb:
                    shots.append({**sb, "mode": "split", "style": "split", "ts": sts,
                                  "act": _active_speaker(sub, [two[0][0], two[1][0]], fps),
                                  "cx": [round(float(v), 4) for v in pa[0]], "cy": round(pa[1], 4), "fh": round(pa[2], 4),
                                  "cx2": [round(float(v), 4) for v in pb[0]], "cy2": round(pb[1], 4), "fh2": round(pb[2], 4)})
                    continue
                path = _subject_path(sub, fps, crop_frac)
                if path is None:
                    shots.append({**sb, "mode": "fit", "style": "fit", "ts": [sts[0]], "cx": [0.5], "cy": 0.5})
                else:
                    cam, cy, style = path
                    shots.append({**sb, "mode": "crop", "style": style, "ts": sts,
                                  "cx": [round(float(v), 4) for v in cam], "cy": round(cy, 4)})
            continue
        path = _subject_path(shot, fps, crop_frac)
        if path is None:
            shots.append({**base, "mode": "fit", "style": "fit", "ts": [ts[0]], "cx": [0.5], "cy": 0.5})
        else:
            cam, cy, style = path
            shots.append({**base, "mode": "crop", "style": style, "ts": ts,
                          "cx": [round(float(v), 4) for v in cam], "cy": round(cy, 4)})
    merged = []
    for sh in shots:
        if merged and sh["t1"] - sh["t0"] < 1.0 and sh["mode"] != merged[-1]["mode"]:
            continue  # flicker / transition frames: the previous layout simply continues
        if merged and sh["mode"] in ("fit", "game", "stack", "screen") and sh["mode"] == merged[-1]["mode"]:
            merged[-1]["t1"] = sh["t1"]
            continue
        merged.append(sh)
    return {"shots": merged}


def _find_facecam(samples, need_border: bool = False) -> list | None:
    """A webcam overlay: a live face that sits in the same spot for most of the range, ideally inside a box
    with hard borders. Returns the overlay rectangle [x, y, w, h] (normalized)."""
    lo, hi = 0.07, (0.35 if need_border else 0.6)   # filling the frame = camera shot; tiny = avatar / HUD icon
    pts = [(bx, by, bw, bh) for s in samples for (bx, by, bw, bh) in s["boxes"] if lo <= bh <= hi]
    if len(pts) < max(3, 0.3 * len(samples)):
        return None
    P = np.array(pts)
    cx, cy = P[:, 0] + P[:, 2] / 2, P[:, 1] + P[:, 3] / 2
    best = None
    for i in range(len(P)):
        m = (np.abs(cx - cx[i]) < 0.025) & (np.abs(cy - cy[i]) < 0.04)
        pres = m.sum() / len(samples)
        if pres >= 0.35 and (best is None or pres > best[0]):
            best = (pres, m)
    if best is None:
        return None
    m = best[1]
    fx, fy = float(np.median(cx[m])), float(np.median(cy[m]))
    fw, fh = float(np.median(P[m, 2])), float(np.median(P[m, 3]))
    if fh > (0.35 if need_border else 0.6) or fh < 0.07:   # filling the frame = camera shot; tiny = HUD icon
        return None
    th = [s["thumb"] for s in samples if s.get("thumb") is not None]
    if len(th) >= 3:   # a real webcam is alive; a portrait / avatar is a still image
        H, W = th[0].shape
        x0, x1 = int((fx - fw / 2) * W), int((fx + fw / 2) * W) + 1
        y0, y1 = int((fy - fh / 2) * H), int((fy + fh / 2) * H) + 1
        crops = [t[max(0, y0):y1, max(0, x0):x1].astype(np.float32) for t in th]
        motion = float(np.mean([np.abs(crops[i] - crops[i - 1]).mean() for i in range(1, len(crops))]))
    else:
        motion = 9.0
    # the overlay's exact box, from its borders (median over frames)
    face = (fx - fw / 2, fy - fh / 2, fw, fh)
    found = [_cam_borders(s["gray"], face) for s in samples if s.get("gray") is not None]
    sides = []
    for k in range(4):
        vals = [f[k] for f in found if f[k] is not None]
        sides.append(float(np.median(vals)) if found and len(vals) >= 0.5 * len(found) else None)
    n_found = sum(v is not None for v in sides)
    if need_border and n_found < 3:
        return None
    # someone sitting still at a desk moves little; a framed webcam only has to show some life
    if motion < (0.6 if n_found >= 3 else 2.0):
        return None
    L, R, T, B = sides
    if L is None and R is not None:
        L = max(0.0, fx - (R - fx))
    if R is None and L is not None:
        R = min(1.0, fx + (fx - L))
    if L is None:
        L, R = max(0.0, fx - fw * 1.5), min(1.0, fx + fw * 1.5)
    if T is None and B is not None:
        T = max(0.0, B - (R - L) * 16 / 9 * 9 / 16 * (16 / 9))
    if B is None and T is not None:
        B = min(1.0, T + (R - L) * (16 / 9) * (9 / 16) * (16 / 9) * 0.75)
    if T is None:
        T, B = max(0.0, fy - fh * 1.1), min(1.0, fy + fh * 1.3)
    if R - L < fw * 1.2 or B - T < fh * 1.2:
        return None
    if need_border:   # a webcam box is landscape-ish and small; a tall box around a person is just a camera shot
        pix_aspect = (R - L) * 16 / ((B - T) * 9)
        if n_found < 4 or not (0.9 <= pix_aspect <= 2.4) or (R - L) * (B - T) > 0.2:
            return None
    return [round(L, 4), round(T, 4), round(R - L, 4), round(B - T, 4)]


def _content_beside(cam) -> list:
    """For a webcam placed beside the main content (chess board, code, slides): the content area."""
    x, y, w, h = cam
    left, right = x, 1 - (x + w)
    if max(left, right) < 0.35:
        return [0.0, 0.0, 1.0, 1.0]
    return [0.0, 0.0, round(left, 4), 1.0] if left >= right else [round(x + w, 4), 0.0, round(right, 4), 1.0]


class Camera:
    """Evaluate a camera plan at any source time. `shot_at` picks the shot; the renderer can override it
    to switch on the exact frame of a cut."""

    def __init__(self, plan: dict | None):
        self.shots = (plan or {}).get("shots", []) if isinstance(plan, dict) else []

    def shot_at(self, t: float) -> int:
        k = 0
        for i, sh in enumerate(self.shots):
            if t >= sh["t0"]:
                k = i
        return k

    def view(self, k: int, t: float) -> dict:
        if not self.shots:
            return {"mode": "crop", "cx": 0.5, "cy": 0.45}
        sh = self.shots[max(0, min(k, len(self.shots) - 1))]
        ts = sh["ts"]

        def at(arr):
            return float(np.interp(t, ts, arr)) if len(ts) > 1 and len(arr) == len(ts) else float(arr[0])

        v = {"mode": sh["mode"], "cx": at(sh["cx"]), "cy": sh.get("cy", 0.45), "fh": sh.get("fh", 0.2)}
        if "cx2" in sh:
            v.update({"cx2": at(sh["cx2"]), "cy2": sh.get("cy2", 0.45), "fh2": sh.get("fh2", 0.2)})
        if "act" in sh and len(sh["act"]) == len(ts):
            i = int(np.clip(np.searchsorted(ts, t, side="right") - 1, 0, len(ts) - 1))
            v["act"] = int(sh["act"][i])
        if sh["mode"] == "react":
            v["rect"] = sh["rect"]
        if sh["mode"] == "screen":
            v["cam"], v["content"] = sh["cam"], sh["content"]
        if sh["mode"] == "stack":
            v["cam"] = sh["cam"]
        return v

    def pos(self, k: int, t: float) -> tuple[float, float, str]:
        v = self.view(k, t)
        return v["cx"], v["cy"], v["mode"]


def interp_track(plan, t: float):
    cam = Camera(plan)
    return cam.pos(cam.shot_at(t), t)


def thumbnail(path: str, t: float, out: str, width: int = 480):
    import subprocess

    subprocess_cmd = [ffmpeg_bin(), "-nostdin", "-v", "error", "-y", "-ss", f"{max(0, t):.2f}", "-i", path,
                      "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", out]
    from .util import run

    run(subprocess_cmd, check=False)
