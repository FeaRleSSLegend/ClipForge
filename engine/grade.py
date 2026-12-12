"""Colour grading presets as ffmpeg filter chains (+ manual sliders and .cube LUTs)."""
from __future__ import annotations

PRESETS = {
    "none": {"label": "None", "f": ""},
    "vibrant": {"label": "Vibrant", "f": "eq=contrast=1.06:saturation=1.3,unsharp=5:5:0.35:5:5:0"},
    "cinematic": {"label": "Cinematic teal & orange",
                  "f": "colorbalance=rs=-0.07:gs=-0.02:bs=0.09:rm=0.02:bm=-0.02:rh=0.09:gh=0.02:bh=-0.08,"
                       "eq=contrast=1.1:saturation=1.08:gamma=0.97,vignette=angle=PI/5"},
    "warm": {"label": "Warm golden",
             "f": "colorbalance=rs=0.05:gs=0.02:bs=-0.06:rm=0.07:gm=0.02:bm=-0.06:rh=0.05:bh=-0.05,"
                  "eq=contrast=1.04:saturation=1.14:gamma=1.02"},
    "cool": {"label": "Cool clean", "f": "colorbalance=rs=-0.04:bs=0.06:rm=-0.03:bm=0.05:rh=-0.02:bh=0.03,"
                                         "eq=contrast=1.05:saturation=1.05:brightness=0.01"},
    "moody": {"label": "Moody", "f": "eq=contrast=1.16:saturation=0.78:brightness=-0.03:gamma=0.94,"
                                     "colorbalance=bs=0.05:bm=0.03,vignette=angle=PI/4"},
    "bright": {"label": "Bright & airy", "f": "eq=brightness=0.04:contrast=1.03:saturation=1.1:gamma=1.07"},
    "film": {"label": "Film", "f": "curves=all='0/0.05 0.5/0.5 1/0.94',colorbalance=rs=0.03:bs=-0.03:rh=0.03:bh=-0.04,"
                                   "eq=saturation=0.88:contrast=1.04,noise=alls=7:allf=t"},
    "bw": {"label": "Black & white punch", "f": "hue=s=0,eq=contrast=1.22:brightness=0.01"},
}


def filter_chain(preset: str = "none", brightness: float = 0.0, contrast: float = 1.0, saturation: float = 1.0,
                 warmth: float = 0.0, lut_file: str | None = None) -> str:
    parts = []
    p = PRESETS.get(preset or "none", PRESETS["none"])["f"]
    if p:
        parts.append(p)
    if lut_file:
        parts.append(f"lut3d=file='{lut_file}'")
    if abs(brightness) > 1e-3 or abs(contrast - 1) > 1e-3 or abs(saturation - 1) > 1e-3:
        parts.append(f"eq=brightness={brightness:.3f}:contrast={contrast:.3f}:saturation={saturation:.3f}")
    if abs(warmth) > 1e-3:
        w = max(-1.0, min(1.0, warmth))
        parts.append(f"colorbalance=rs={0.06 * w:.3f}:bs={-0.06 * w:.3f}:rm={0.08 * w:.3f}:bm={-0.08 * w:.3f}:"
                     f"rh={0.05 * w:.3f}:bh={-0.05 * w:.3f}")
    return ",".join(parts)
