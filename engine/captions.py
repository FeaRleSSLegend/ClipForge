"""Animated word-by-word captions + hook titles + text overlays as an ASS subtitle file.

Every line is measured with the real font before it is written, so captions always fit
inside the frame: long chunks wrap to two lines, and anything still too wide is shrunk.
"""
from __future__ import annotations

import re
from functools import lru_cache

from PIL import ImageFont

from .util import FONTS_DIR

ASPECTS = {"9:16": (1080, 1920), "1:1": (1080, 1080), "4:5": (1080, 1350), "16:9": (1920, 1080), "3:4": (1080, 1440)}

FONTS = {  # ASS family name -> file
    "Montserrat Black": "Montserrat-Black.ttf",
    "Montserrat ExtraBold": "Montserrat-ExtraBold.ttf",
    "Anton": "Anton-Regular.ttf",
    "Bebas Neue": "BebasNeue-Regular.ttf",
    "Luckiest Guy": "LuckiestGuy-Regular.ttf",
}

# colours are RGB hex; converted to ASS &HAABBGGRR
CAPTION_STYLES = {
    "bold_pop": {"label": "Bold Pop", "font": "Montserrat Black", "size": 0.088, "upper": True, "color": "FFFFFF",
                 "highlight": "FFE600", "outline": 0.0075, "outline_color": "000000", "shadow": 0.003, "pop": 1.08,
                 "max_words": 3, "box": False},
    "neon": {"label": "Neon", "font": "Anton", "size": 0.1, "upper": True, "color": "FFFFFF", "highlight": "39FF14",
             "outline": 0.0065, "outline_color": "000000", "shadow": 0.0, "pop": 1.1, "max_words": 3, "box": False},
    "comic": {"label": "Comic", "font": "Luckiest Guy", "size": 0.084, "upper": True, "color": "FFFFFF",
              "highlight": "FF7A1A", "outline": 0.008, "outline_color": "000000", "shadow": 0.004, "pop": 1.08,
              "max_words": 3, "box": False},
    "boxed": {"label": "Boxed", "font": "Bebas Neue", "size": 0.1, "upper": True, "color": "FFFFFF",
              "highlight": "FFE600", "outline": 0.012, "outline_color": "000000", "shadow": 0.0, "pop": 1.0,
              "max_words": 4, "box": True},
    "karaoke": {"label": "Karaoke Fill", "font": "Montserrat Black", "size": 0.078, "upper": True, "color": "FFFFFF",
                "highlight": "FFFFFF", "unspoken": "9A9A9A", "outline": 0.006, "outline_color": "000000",
                "shadow": 0.002, "pop": 1.0, "max_words": 4, "box": False, "karaoke": True},
    "clean": {"label": "Clean", "font": "Montserrat ExtraBold", "size": 0.056, "upper": False, "color": "FFFFFF",
              "highlight": None, "outline": 0.0045, "outline_color": "000000", "shadow": 0.003, "pop": 1.0,
              "max_words": 6, "box": False},
}

HOOK_STYLES = {
    "white_box": {"label": "White box", "font": "Anton", "text": "000000", "box": "FFFFFF"},
    "yellow_box": {"label": "Yellow box", "font": "Anton", "text": "000000", "box": "FFE600"},
    "red_box": {"label": "Red box", "font": "Anton", "text": "FFFFFF", "box": "E62E2E"},
    "black_box": {"label": "Black box", "font": "Anton", "text": "FFFFFF", "box": "111111"},
    "outline": {"label": "Big outline", "font": "Montserrat Black", "text": "FFFFFF", "box": None},
}


def ass_color(rgb: str, alpha: int = 0) -> str:
    rgb = rgb.lstrip("#")
    r, g, b = rgb[0:2], rgb[2:4], rgb[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def ass_time(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ")


@lru_cache(maxsize=32)
def _em_ratio(fontfile: str) -> float:
    """libass sizes a font so (winAscent + winDescent) == Fontsize. Return em/Fontsize."""
    try:
        from fontTools.ttLib import TTFont

        f = TTFont(str(FONTS_DIR / fontfile))
        upem = f["head"].unitsPerEm
        os2 = f["OS/2"]
        tot = os2.usWinAscent + os2.usWinDescent
        if tot <= 0:
            tot = f["hhea"].ascent - f["hhea"].descent
        return upem / tot
    except Exception:
        return 0.8


@lru_cache(maxsize=256)
def _pil_font(fontfile: str, px: int):
    return ImageFont.truetype(str(FONTS_DIR / fontfile), px)


def text_width(text: str, family: str, ass_size: float, spacing: float = 0.0) -> float:
    ff = FONTS.get(family, "Montserrat-Black.ttf")
    px = max(4, int(round(ass_size * _em_ratio(ff))))
    w = _pil_font(ff, px).getlength(text)
    return w + spacing * max(0, len(text) - 1)


def fit_lines(words: list[str], family: str, size: float, max_w: float, max_lines: int = 2, pad: float = 0.0):
    """Split words into <= max_lines balanced lines; return (lines, size) with size shrunk if needed."""
    text = " ".join(words)
    if text_width(text, family, size) + pad <= max_w or len(words) == 1:
        lines = [text]
    else:
        best = None
        n = len(words)
        if max_lines >= 2:
            for k in range(1, n):
                l1, l2 = " ".join(words[:k]), " ".join(words[k:])
                w = max(text_width(l1, family, size), text_width(l2, family, size))
                if best is None or w < best[0]:
                    best = (w, [l1, l2])
        if max_lines >= 3 and n >= 3 and best and best[0] + pad > max_w:
            for a in range(1, n - 1):
                for b in range(a + 1, n):
                    ls = [" ".join(words[:a]), " ".join(words[a:b]), " ".join(words[b:])]
                    w = max(text_width(x, family, size) for x in ls)
                    if w < best[0]:
                        best = (w, ls)
        lines = best[1] if best else [text]
    widest = max(text_width(l, family, size) for l in lines) + pad
    if widest > max_w:
        size = size * max_w / widest
    return lines, size


def chunk_words(words: list[dict], max_words: int) -> list[list[dict]]:
    chunks, cur = [], []
    for i, w in enumerate(words):
        if cur:
            gap = w["start"] - cur[-1]["end"]
            prev = cur[-1]["text"]
            dur = w["end"] - cur[0]["start"]
            if (len(cur) >= max_words or gap > 0.45 or re.search(r"[.!?…]$", prev)
                    or (re.search(r"[,;:]$", prev) and len(cur) >= 2) or dur > 1.9):
                chunks.append(cur)
                cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


def _layout(W: int, H: int, position: str):
    vertical = H > W
    ref = min(W, H)
    max_w = W * (0.86 if vertical else 0.72)
    if position == "top":
        return 8, int(H * (0.2 if vertical else 0.08)), ref, max_w
    if position == "middle":
        return 5, 0, ref, max_w
    # 'bottom' (default): lower third, above the platform UI on phones
    return 2, int(H * (0.25 if vertical else 0.1)), ref, max_w


def build_ass(W: int, H: int, words: list[dict], total: float, style_key: str = "bold_pop",
              position: str = "bottom", size_scale: float = 1.0, max_words: int | None = None,
              hook: dict | None = None, texts: list[dict] | None = None, show_captions: bool = True,
              highlight_color: str | None = None) -> str:
    st = dict(CAPTION_STYLES.get(style_key, CAPTION_STYLES["bold_pop"]))
    if highlight_color:
        st["highlight"] = highlight_color.lstrip("#")
    align, margin_v, ref, max_w = _layout(W, H, position)
    size = st["size"] * ref * size_scale / _em_ratio(FONTS.get(st["font"], "Montserrat-Black.ttf"))
    outline = max(1.0, st["outline"] * ref)
    shadow = st["shadow"] * ref
    fam = st["font"]
    border_style = 3 if st.get("box") else 1
    secondary = ass_color(st.get("unspoken", st["color"]))
    styles = [
        f"Style: Cap,{fam},{size:.1f},{ass_color(st['color'])},{secondary},{ass_color(st['outline_color'])},"
        f"{ass_color('000000', 0x60)},0,0,0,0,100,100,0,0,{border_style},{outline:.1f},{shadow:.1f},{align},"
        f"{int(W * 0.05)},{int(W * 0.05)},{margin_v},1"
    ]
    events = []

    if show_captions and words:
        chunks = chunk_words(words, max_words or st["max_words"])
        for ci, ch in enumerate(chunks):
            toks = [(w["text"].upper() if st["upper"] else w["text"]) for w in ch]
            toks = [re.sub(r"[\"“”]", "", t) for t in toks]
            if st["upper"]:  # drop trailing commas/periods for the punchy styles
                toks = [re.sub(r"[,.;:]+$", "", t) for t in toks]
            pad = 2 * outline + (0.12 * size if st["pop"] > 1 else 0)
            lines, fs = fit_lines(toks, fam, size, max_w, 2, pad)
            # map tokens to lines for \N placement
            breaks, acc = set(), 0
            for ln in lines[:-1]:
                acc += len(ln.split())
                breaks.add(acc)
            c_start = ch[0]["start"]
            c_end = ch[-1]["end"] + 0.25
            if ci + 1 < len(chunks):
                c_end = min(c_end, chunks[ci + 1][0]["start"])
            fs_tag = f"\\fs{fs:.1f}" if abs(fs - size) > 0.5 else ""
            enter = "\\fscx88\\fscy88\\t(0,90,\\fscx100\\fscy100)"
            if st.get("karaoke"):
                parts = []
                for k, (w, t) in enumerate(zip(ch, toks)):
                    if k in breaks:
                        parts.append("\\N")
                    dur_cs = max(1, int(round(((ch[k + 1]["start"] if k + 1 < len(ch) else w["end"]) - w["start"]) * 100)))
                    parts.append(f"{{\\kf{dur_cs}}}{esc(t)}" + (" " if k + 1 < len(ch) and (k + 1) not in breaks else ""))
                lead = max(0, int(round((ch[0]["start"] - c_start) * 100)))
                events.append((c_start, c_end, f"{{{fs_tag}{enter}}}{{\\k{lead}}}" + "".join(parts)))
                continue
            for k, w in enumerate(ch):
                e_start = c_start if k == 0 else w["start"]
                e_end = ch[k + 1]["start"] if k + 1 < len(ch) else c_end
                if e_end <= e_start:
                    continue
                parts = []
                for j, t in enumerate(toks):
                    if j in breaks:
                        parts.append("\\N")
                    sep = " " if j + 1 < len(toks) and (j + 1) not in breaks else ""
                    if j == k and st.get("highlight"):
                        pop = st["pop"]
                        anim = f"\\fscx{pop * 100:.0f}\\fscy{pop * 100:.0f}" if pop > 1 else ""
                        parts.append(f"{{\\c{ass_color(st['highlight'])}{anim}}}{esc(t)}{{\\r}}" + sep)
                    else:
                        parts.append(esc(t) + sep)
                txt = "".join(parts)
                if fs_tag:  # \r resets size; re-apply after each reset
                    txt = txt.replace("{\\r}", "{\\r\\fs%.1f}" % fs)
                head = "{" + fs_tag + (enter if k == 0 else "") + "}"
                events.append((e_start, min(e_end, total), head + txt))

    if hook and hook.get("text"):
        hs = HOOK_STYLES.get(hook.get("style", "white_box"), HOOK_STYLES["white_box"])
        vertical = H > W
        hsize = (0.072 if vertical else 0.052) * ref * float(hook.get("size", 1.0)) / _em_ratio(FONTS.get(hs["font"], "Anton-Regular.ttf"))
        hfam = hs["font"]
        boxed = hs["box"] is not None
        pad = 0.022 * ref if boxed else 0.008 * ref
        txt = hook["text"].strip()
        words_h = (txt.upper() if hook.get("upper", True) else txt).split()
        lines, hfs = fit_lines(words_h, hfam, hsize, W * 0.84, 3, 2 * pad)
        hv = int(H * (0.12 if vertical else 0.07))
        if boxed:
            styles.append(f"Style: Hook,{hfam},{hfs:.1f},{ass_color(hs['text'])},{ass_color(hs['text'])},"
                          f"{ass_color(hs['box'])},{ass_color(hs['box'])},0,0,0,0,100,100,0,0,3,{pad:.1f},0,8,"
                          f"{int(W * 0.06)},{int(W * 0.06)},{hv},1")
        else:
            styles.append(f"Style: Hook,{hfam},{hfs:.1f},{ass_color(hs['text'])},{ass_color(hs['text'])},"
                          f"{ass_color('000000')},{ass_color('000000', 0x50)},0,0,0,0,100,100,0,0,1,{pad:.1f},"
                          f"{0.004 * ref:.1f},8,{int(W * 0.06)},{int(W * 0.06)},{hv},1")
        h_end = total if hook.get("duration", 3.5) in (0, None, "all") else min(total, float(hook.get("duration", 3.5)))
        body = "\\N".join(esc(l) for l in lines)
        events.append((0.0, h_end, "{\\fad(120,180)\\fscx85\\fscy85\\t(0,140,\\fscx100\\fscy100)}" + body, "Hook"))

    for i, tx in enumerate(texts or []):
        if not tx.get("text"):
            continue
        name = f"Txt{i}"
        pos = tx.get("position", "center")
        al = {"top": 8, "center": 5, "bottom": 2}.get(pos, 5)
        mv = int(H * 0.2) if pos in ("top", "bottom") else 0
        tfam = tx.get("font", "Montserrat Black")
        tsize = 0.07 * ref * float(tx.get("size", 1.0)) / _em_ratio(FONTS.get(tfam, "Montserrat-Black.ttf"))
        tlines, tfs = fit_lines(tx["text"].upper().split() if tx.get("upper", True) else tx["text"].split(),
                                tfam, tsize, W * 0.84, 3, 0.02 * ref)
        col = tx.get("color", "FFFFFF")
        box = tx.get("box")
        if box:
            styles.append(f"Style: {name},{tfam},{tfs:.1f},{ass_color(col)},{ass_color(col)},{ass_color(box)},"
                          f"{ass_color(box)},0,0,0,0,100,100,0,0,3,{0.02 * ref:.1f},0,{al},40,40,{mv},1")
        else:
            styles.append(f"Style: {name},{tfam},{tfs:.1f},{ass_color(col)},{ass_color(col)},{ass_color('000000')},"
                          f"{ass_color('000000', 0x50)},0,0,0,0,100,100,0,0,1,{0.007 * ref:.1f},{0.003 * ref:.1f},"
                          f"{al},40,40,{mv},1")
        s0, s1 = float(tx.get("start", 0)), float(tx.get("end", min(total, 3)))
        events.append((s0, min(total, s1), "{\\fad(100,150)\\fscx80\\fscy80\\t(0,120,\\fscx100\\fscy100)}"
                       + "\\N".join(esc(l) for l in tlines), name))

    head = (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 2\n"
            f"ScaledBorderAndShadow: yes\nYCbCr Matrix: TV.709\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
            "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
            "MarginL, MarginR, MarginV, Encoding\n" + "\n".join(styles) +
            "\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    lines_out = []
    for ev in events:
        s, e, txt = ev[0], ev[1], ev[2]
        sty = ev[3] if len(ev) > 3 else "Cap"
        layer = 1 if sty != "Cap" else 0
        lines_out.append(f"Dialogue: {layer},{ass_time(s)},{ass_time(e)},{sty},,0,0,0,,{txt}")
    return head + "\n".join(lines_out) + "\n"
