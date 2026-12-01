"""Step 5 — transparent title cards (PNG) drawn over the animated background."""
import math
import random
import re
import zlib
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .util import ROOT

FONTS = ROOT / "assets" / "fonts"


def _font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / f"Inter-{weight}.otf"), size)


def _brand_font(size: int) -> ImageFont.FreeTypeFont:
    """Space Grotesk Bold (Chrono IA logo font) when present, else Inter Black."""
    f = FONTS / "SpaceGrotesk-Bold.ttf"
    return ImageFont.truetype(str(f), size) if f.exists() else _font("Black", size)


def _logo_on(cfg) -> bool:
    return bool(cfg["video"].get("logo"))


# ── Chrono IA emblem: white disc, red ¾ arc (from 9 o'clock clockwise to 6 o'clock), black "IA" ──
ARC_START, ARC_SPAN = 180, 270      # PIL angles: 0° = 3 o'clock, clockwise


def emblem(cfg, size: int, progress: float = 1.0, text_alpha: int = 255, scale: int = 3) -> Image.Image:
    """The logo at `size` px. progress 0..1 draws the arc like a chronometer hand (for the intro)."""
    c = cfg["video"]["colors"]
    S = size * scale
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((0, 0, S - 1, S - 1), fill=(255, 255, 255, 255))
    m = S * 0.17                     # arc inset
    w = max(2, int(S * 0.075))       # arc thickness
    box = (m, m, S - m, S - m)
    end = ARC_START + ARC_SPAN * max(0.0, min(1.0, progress))
    if progress > 0:
        d.arc(box, ARC_START, end, fill=_rgb(c["accent"]), width=w)
        # round caps: start dot + moving hand tip
        r = (S - 2 * m) / 2 - w / 2
        cx = cy = S / 2
        for ang in (ARC_START, end):
            x, y = cx + r * math.cos(math.radians(ang)), cy + r * math.sin(math.radians(ang))
            d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=_rgb(c["accent"]))
    if text_alpha > 0:
        f = _brand_font(int(S * 0.30))
        tw = d.textlength("IA", font=f)
        bb = d.textbbox((0, 0), "IA", font=f)
        d.text(((S - tw) / 2, (S - (bb[3] + bb[1])) / 2), "IA", font=f, fill=(17, 17, 17, text_alpha))
    return img.resize((size, size), Image.LANCZOS)


def logo_frames(cfg, size: int, outdir: Path, fps: int) -> tuple[Path, int]:
    """Intro animation: disc pops in, the red arc sweeps ¾ of a turn, "IA" fades in.
    PNG sequence logo_000.png … (render.py holds the last frame). Returns (pattern, n_frames)."""
    outdir.mkdir(parents=True, exist_ok=True)
    pop, sweep, txt = int(0.20 * fps), int(0.75 * fps), int(0.25 * fps)
    n = pop + sweep + txt + 1
    for i in range(n):
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        p_pop = min(1.0, i / max(1, pop))
        k = 1 - (1 - p_pop) ** 3
        s = max(2, int(size * (0.6 + 0.4 * k)))
        p_arc = 0.0 if i < pop else min(1.0, (i - pop) / sweep)
        e = 1 - (1 - p_arc) ** 3
        t_a = 0 if i < pop + sweep * 0.6 else int(255 * min(1.0, (i - pop - sweep * 0.6) / (sweep * 0.4 + txt)))
        em = emblem(cfg, s, e, t_a)
        em.putalpha(em.getchannel("A").point(lambda a: int(a * k)))
        canvas.alpha_composite(em, ((size - s) // 2, (size - s) // 2))
        canvas.save(outdir / f"logo_{i:03d}.png")
    return outdir / "logo_%03d.png", n


def _rgb(hex_color: str, alpha: int = 255):
    h = hex_color.lstrip("#").removeprefix("0x")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) + (alpha,)


def _wrap(draw, text, font, max_w):
    words, lines, cur = text.split(), [], ""
    for w in words:
        test = f"{cur} {w}".strip()
        if draw.textlength(test, font=font) <= max_w:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _fit(draw, text, weight, max_w, max_lines, start, minimum):
    size = start
    while size > minimum:
        f = _font(weight, size)
        lines = _wrap(draw, text, f, max_w)
        if len(lines) <= max_lines and all(draw.textlength(l, font=f) <= max_w for l in lines):
            return f, lines
        size -= 4
    f = _font(weight, minimum)
    return f, _wrap(draw, text, f, max_w)


def _glow(img, xy, r, color, alpha=110, blur=140):
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x, y = xy
    d.ellipse((x - r, y - r, x + r, y + r), fill=_rgb(color, alpha))
    layer = layer.filter(ImageFilter.GaussianBlur(blur))
    img.alpha_composite(layer)


def _pill(draw, x, y, text, font, fg, bg, pad_x=30, pad_y=16, anchor="l"):
    w = draw.textlength(text, font=font)
    asc, desc = font.getmetrics()
    h = asc + desc
    if anchor == "c":
        x = x - (w + 2 * pad_x) / 2
    draw.rounded_rectangle((x, y, x + w + 2 * pad_x, y + h + 2 * pad_y), radius=(h + 2 * pad_y) / 2, fill=bg)
    draw.text((x + pad_x, y + pad_y), text, font=font, fill=fg)
    return y + h + 2 * pad_y


def _center(draw, y, text, font, fill, W):
    w = draw.textlength(text, font=font)
    draw.text(((W - w) / 2, y), text, font=font, fill=fill)


HOOK_SHIFT_AVATAR = -330  # hook title block moves up when the avatar is on (see src/avatar.py)


def _brand(draw, cfg, img=None):
    c = cfg["video"]["colors"]
    x = 70
    if img is not None and _logo_on(cfg):
        img.alpha_composite(emblem(cfg, 72), (x, 172))
        x += 86
    _pill(draw, x, 175, cfg["video"]["brand"], _font("Bold", 34), _rgb(c["text"]), _rgb(c["accent"], 230))


LOGO_HOOK = 260            # emblem size on the hook (animated, see logo_frames)
LOGO_HOOK_Y = 120          # top of the emblem on the hook with the avatar (+ HOOK_SHIFT without it)


def logo_hook_y(cfg) -> int:
    return LOGO_HOOK_Y + (0 if cfg.get("_avatar") else -HOOK_SHIFT_AVATAR)


def _hook_card_logo(cfg, date_fr: str, n_stories: int, path: Path):
    """Chrono IA hook: [animated emblem] · CHRONO IA · date · tagline — the big avatar sits below."""
    v, c = cfg["video"], cfg["video"]["colors"]
    W, H = v["width"], v["height"]
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    y0 = logo_hook_y(cfg)
    _glow(img, (W * 0.5, y0 + LOGO_HOOK / 2), 300, c["accent"], alpha=90)
    d = ImageDraw.Draw(img)
    # brand on one line: first words white, last word (IA) red
    words = v["brand"].split()
    l1, l2 = " ".join(words[:-1]), words[-1]
    size = 140
    while size > 90:
        f = _brand_font(size)
        w1, w2, sp = d.textlength(l1, font=f), d.textlength(l2, font=f), d.textlength(" ", font=f)
        if w1 + sp + w2 <= W - 120:
            break
        size -= 6
    x = (W - (w1 + sp + w2)) / 2
    ty = y0 + LOGO_HOOK + 24
    d.text((x, ty), l1, font=f, fill=_rgb(c["text"]))
    d.text((x + w1 + sp, ty), l2, font=f, fill=_rgb(c["accent2"]))
    tagline = v.get("hook_tagline", "{n} actus IA à ne pas rater").format(n=n_stories)
    _center(d, ty + size + 30, tagline, _font("SemiBold", 52), _rgb(c["text"]), W)
    _pill(d, W / 2, ty + size + 100, date_fr.capitalize(), _font("SemiBold", 36), _rgb(c["muted"]),
          (255, 255, 255, 34), anchor="c")
    img.save(path)


def hook_card(cfg, date_fr: str, n_stories: int, path: Path):
    if _logo_on(cfg):
        return _hook_card_logo(cfg, date_fr, n_stories, path)
    v, c = cfg["video"], cfg["video"]["colors"]
    W, H = v["width"], v["height"]
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    # with the avatar the title block moves up: the big avatar sits under it during the hook
    dy = HOOK_SHIFT_AVATAR if cfg.get("_avatar") else 0
    _glow(img, (W * 0.25, H * 0.33 + dy), 330, c["accent"])
    _glow(img, (W * 0.8, H * 0.5 + dy), 280, c["accent2"], alpha=80)
    d = ImageDraw.Draw(img)
    _pill(d, W / 2, 470 + dy, date_fr.capitalize(), _font("SemiBold", 40), _rgb(c["text"]),
          (255, 255, 255, 40), anchor="c")
    words = v["brand"].split()
    split = max(1, len(words) - 2)
    l1, l2 = " ".join(words[:split]), " ".join(words[split:])
    _center(d, 620 + dy, l1, _font("Black", 190), _rgb(c["text"]), W)
    _center(d, 830 + dy, l2, _font("Black", 190), _rgb(c["accent2"]), W)
    tagline = v.get("hook_tagline", "{n} actus IA à ne pas rater").format(n=n_stories)
    _center(d, 1090 + dy, tagline, _font("SemiBold", 56), _rgb(c["muted"]), W)
    img.save(path)


def story_card(cfg, idx: int, total: int, headline: str, source: str, path: Path):
    v, c = cfg["video"], cfg["video"]["colors"]
    W, H = v["width"], v["height"]
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _glow(img, (W * (0.2 if idx % 2 else 0.8), H * 0.42), 320, c["accent"])
    _glow(img, (W * (0.85 if idx % 2 else 0.15), H * 0.62), 240, c["accent2"], alpha=70)
    d = ImageDraw.Draw(img)
    _brand(d, cfg, img)
    # compact layout with the avatar: everything a bit higher so the key figure ends above the
    # subtitles, which sit right above the avatar
    compact = True   # cards sit high: footage stays visible in the middle, big captions fit below the key figure
    num_y, top, box_pad, pill_gap = (215, 450, 70, 18) if compact else (270, 540, 90, 30)
    num_f = _font("Black", 190)
    d.text((70, num_y), f"{idx:02d}", font=num_f, fill=_rgb(c["accent2"]))
    nw = d.textlength(f"{idx:02d}", font=num_f)
    d.text((70 + nw + 18, num_y + 115), f"/ {total:02d}", font=_font("Bold", 58), fill=_rgb(c["muted"], 200))
    # headline card
    f, lines = _fit(d, headline, "ExtraBold", W - 2 * 110, 3, 100, 64)
    asc, desc = f.getmetrics()
    lh = int((asc + desc) * 1.08)
    box_h = lh * len(lines) + box_pad
    d.rounded_rectangle((60, top, W - 60, top + box_h), radius=44, fill=_rgb(c.get("panel", "#0a0c23"), 165),
                        outline=_rgb(c["accent"], 160), width=3)
    y = top + box_pad // 2
    for line in lines:
        d.text((110, y), line, font=f, fill=_rgb(c["text"]))
        y += lh
    bottom = _pill(d, 60, top + box_h + pill_gap, f"Source : {source}", _font("SemiBold", 38), _rgb(c["text"], 230),
                   (10, 10, 12, 175))
    img.save(path)
    return int(bottom)


# ── animated key figure (count-up) ───────────────────────────
NUM_RE = re.compile(r"[-+−]?\d[\d\s .,]*\d|[-+−]?\d")


def _parse_number(value: str):
    m = NUM_RE.search(value)
    if not m:
        return None
    raw = m.group(0)
    sign = -1 if raw[0] in "-−" else 1
    digits = re.sub(r"[^\d.,]", "", raw)
    # "1 500" / "1,5" / "1.5" / "1,500"
    dec_sep = None
    if "," in digits and "." not in digits and len(digits.split(",")[-1]) != 3:
        dec_sep = ","
    elif "." in digits and "," not in digits and len(digits.split(".")[-1]) != 3:
        dec_sep = "."
    if dec_sep:
        intpart, dec = digits.split(dec_sep)[0].replace(",", "").replace(".", ""), digits.split(dec_sep)[1]
        num, decimals = float(f"{intpart}.{dec}"), len(dec)
    else:
        num, decimals = float(digits.replace(",", "").replace(".", "")), 0
    return value[:m.start()], sign * num, decimals, dec_sep or ",", value[m.end():], raw[0] in "+-−"


def _fmt(n: float, decimals: int, dec_sep: str, signed: bool) -> str:
    s = f"{abs(n):,.{decimals}f}".replace(",", " ").replace(".", dec_sep)
    if signed:
        s = ("−" if n < 0 else "+") + s
    return s


def figure_frames(cfg, value: str, label: str, outdir: Path, fps: int) -> tuple[Path, int, int]:
    """Writes a PNG sequence (fig_000.png …) of the key figure counting up. Returns (pattern, n_frames, height)."""
    c = cfg["video"]["colors"]
    W, Hh = cfg["video"]["width"], 270
    outdir.mkdir(parents=True, exist_ok=True)
    parsed = _parse_number(value)
    delay, count = int(0.35 * fps), int(0.9 * fps)
    n = delay + count + 1
    vf, lf = _font("Black", 140), _font("SemiBold", 42)
    for i in range(n):
        img = Image.new("RGBA", (W, Hh), (0, 0, 0, 0))
        if i >= delay:
            p = min(1.0, (i - delay) / count)
            e = 1 - (1 - p) ** 3  # ease-out
            if parsed:
                pre, num, decs, sep, post, signed = parsed
                txt = f"{pre}{_fmt(num * e, decs, sep, signed)}{post}".strip()
            else:
                txt = value
            alpha = int(255 * min(1.0, p * 3))
            d = ImageDraw.Draw(img)
            d.text((70, 0), txt, font=vf, fill=_rgb(c["accent2"], alpha))
            tw = d.textlength(txt, font=vf)
            # underline bar that grows with the count
            d.rounded_rectangle((72, 172, 72 + max(8, tw * e), 182), radius=5, fill=_rgb(c["accent"], alpha))
            if label:
                d.text((72, 186), label, font=lf, fill=_rgb(c["muted"], alpha))
        img.save(outdir / f"fig_{i:03d}.png")
    return outdir / "fig_%03d.png", n, Hh


# ── drifting particles layer (tileable, 2× height for scrolling) ──
def particles(cfg, path: Path, seed: int = 7):
    W, H = cfg["video"]["width"], cfg["video"]["height"]
    rnd = random.Random(seed)
    tile = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(tile)
    for _ in range(70):
        x, y, r = rnd.uniform(0, W), rnd.uniform(0, H), rnd.choice([2, 2, 3, 3, 4, 6])
        a = rnd.randint(40, 130)
        col = rnd.choice([cfg["video"]["colors"]["accent2"], cfg["video"]["colors"]["accent"], "#ffffff"])
        for dy in (0, H, -H):  # wrap so the tile is seamless vertically
            d.ellipse((x - r, y + dy - r, x + r, y + dy + r), fill=_rgb(col, a))
    # faint connecting lines for a "network" look
    pts = [(rnd.uniform(0, W), rnd.uniform(0, H)) for _ in range(18)]
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        if abs(x1 - x2) + abs(y1 - y2) < 700:
            d.line((x1, y1, x2, y2), fill=(255, 255, 255, 22), width=2)
    tile = tile.filter(ImageFilter.GaussianBlur(0.6))
    full = Image.new("RGBA", (W, H * 2), (0, 0, 0, 0))
    full.paste(tile, (0, 0)); full.paste(tile, (0, H))
    full.save(path)


def outro_card(cfg, path: Path):
    """Same CTA in every episode (video.cta_fr)."""
    v, c = cfg["video"], cfg["video"]["colors"]
    W, H = v["width"], v["height"]
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _glow(img, (W * 0.5, H * 0.36), 380, c["accent"], alpha=120)
    _glow(img, (W * 0.7, H * 0.5), 260, c["accent2"], alpha=60)
    if _logo_on(cfg):
        img.alpha_composite(emblem(cfg, 240), ((W - 240) // 2, 220))
    d = ImageDraw.Draw(img)
    cta = v.get("cta_fr", "Abonne-toi pour ne rien rater de l'IA en 1 minute !")
    # "Abonne-toi" big, the rest on two lines with the brand part highlighted
    head, _, rest = cta.partition(" pour ")
    _center(d, 500, head, _font("Black", 140), _rgb(c["text"]), W)
    if rest:
        rest = "pour " + rest
        cut = rest.find(" de ")  # "…rater de" / "l'IA en 1 minute !" or "la santé en 1 minute !"
        l1, l2 = (rest[:cut + 3], rest[cut + 4:]) if cut > 0 else (rest, "")
        _center(d, 700, l1, _font("SemiBold", 62), _rgb(c["muted"]), W)
        if l2:
            f, lines = _fit(d, l2, "ExtraBold", W - 140, 1, 88, 56)
            _center(d, 790, lines[0], f, _rgb(c["accent2"]), W)
    _pill(d, W / 2, 960, v["handle"], _font("Bold", 56), _rgb(c["text"]), _rgb(c["accent"], 235),
          pad_x=44, pad_y=22, anchor="c")
    y = 1130
    if v.get("outro_end_fr"):  # e.g. "Parlez-en à votre médecin." (also spoken, see util.fixed_outro)
        f, lines = _fit(d, v["outro_end_fr"], "SemiBold", W - 140, 1, 50, 36)
        _center(d, 1090, lines[0], f, _rgb(c["muted"]), W)
        y = 1185
    _center(d, y, "▶  À demain !", _font("Bold", 50), _rgb(c["text"], 200), W)
    img.save(path)


def progress_bar(cfg, path: Path, h: int = 10):
    """Gradient fill (accent → accent2) with a glowing head at its right edge.
    It slides in from the left in render.py (x = -W + W·t/T), so the head always marks "now"."""
    v, c = cfg["video"], cfg["video"]["colors"]
    W, pad = v["width"], 24
    img = Image.new("RGBA", (W + pad, h + 2 * pad), (0, 0, 0, 0))
    a, b = _rgb(c["accent"]), _rgb(c["accent2"])
    bar = Image.new("RGBA", (W, h))
    bd = ImageDraw.Draw(bar)
    for x in range(W):
        k = x / (W - 1)
        bd.line((x, 0, x, h), fill=tuple(int(a[i] + (b[i] - a[i]) * k) for i in range(3)) + (240,))
    glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((W - 18, pad + h / 2 - 18, W + 18, pad + h / 2 + 18), fill=_rgb(c["accent2"], 200))
    glow = glow.filter(ImageFilter.GaussianBlur(9))
    img.alpha_composite(glow)
    img.alpha_composite(bar, (0, pad))
    hd = ImageDraw.Draw(img)
    hd.ellipse((W - 9, pad + h / 2 - 9, W + 9, pad + h / 2 + 9), fill=(255, 255, 255, 255))
    img.save(path)
    return pad  # vertical offset of the bar inside the PNG


TIMER = 150            # px, chronometer ring top right
TIMER_FPS = 10         # the ring "ticks" 10×/s (small PNGs, ffmpeg repeats frames up to the video fps)


def timer_frames(cfg, total: float, outdir: Path) -> tuple[Path, int, int, int]:
    """Chronometer ring: a red arc shrinking from 100 % to 0 over the video, remaining seconds in the middle.
    Returns (pattern, n_frames, x, y)."""
    c = cfg["video"]["colors"]
    outdir.mkdir(parents=True, exist_ok=True)
    n = int(total * TIMER_FPS) + 2
    S, sc = TIMER, 3
    f = _brand_font(int(S * sc * 0.42))
    inset, w = S * sc * 0.11, int(S * sc * 0.075)
    box = (inset, inset, S * sc - inset, S * sc - inset)
    for i in range(n):
        rem = max(0.0, total - i / TIMER_FPS)
        img = Image.new("RGBA", (S * sc, S * sc), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((0, 0, S * sc - 1, S * sc - 1), fill=(10, 10, 12, 185))
        d.ellipse(box, outline=(255, 255, 255, 45), width=w)
        frac = min(1.0, rem / total)
        if frac > 0.004:
            d.arc(box, -90, -90 + 360 * frac, fill=_rgb(c["accent"]), width=w)
        txt = str(int(math.ceil(rem)))
        tw = d.textlength(txt, font=f)
        bb = d.textbbox((0, 0), txt, font=f)
        d.text(((S * sc - tw) / 2, (S * sc - (bb[3] + bb[1])) / 2), txt, font=f, fill=(255, 255, 255, 255))
        img.resize((S, S), Image.LANCZOS).save(outdir / f"tm_{i:04d}.png")
    return outdir / "tm_%04d.png", n, cfg["video"]["width"] - S - 56, 150


def scrim(cfg, path: Path):
    """Vertical shade over the footage: darker at the top (title card) and at the bottom (subtitles +
    avatar) so the text stays readable, while the middle of the picture stays bright."""
    v = cfg["video"]
    W, H = v["width"], v["height"]
    col = Image.new("L", (1, H))
    for y in range(H):
        k = y / (H - 1)
        top = max(0.0, 1 - k / 0.46) ** 1.25 * 185
        bot = max(0.0, (k - 0.42) / 0.58) ** 1.2 * 200
        col.putpixel((0, y), int(min(215, top + bot)))
    alpha = col.resize((W, H))
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    img.putalpha(alpha)
    img.save(path)


def light_sweep(cfg, path: Path):
    """Soft diagonal light band that sweeps across the screen at each scene change."""
    v, c = cfg["video"], cfg["video"]["colors"]
    W, H = v["width"], v["height"]
    bw = 520
    img = Image.new("RGBA", (bw * 3, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    skew = 420
    d.polygon([(bw + skew, 0), (2 * bw + skew, 0), (2 * bw - skew, H), (bw - skew, H)], fill=_rgb(c["accent2"], 70))
    d.polygon([(bw + skew + 170, 0), (bw + skew + 260, 0), (bw - skew + 260, H), (bw - skew + 170, H)],
              fill=(255, 255, 255, 80))
    img = img.filter(ImageFilter.GaussianBlur(60))
    img.save(path)


def build_cards(cfg, script: dict, date_fr: str, workdir: Path, total: float = 0.0) -> dict:
    """Returns {"cards": {section: png}, "figures": {section: (pattern, n, y)}, "particles": png,
    "progress": (png, y_pad), "sweep": png, "logo": (pattern, n, x, y) | None, "scrim": png}."""
    cards, figures = {}, {}
    p = workdir / "card_hook.png"
    hook_card(cfg, date_fr, len(script["stories"]), p)
    cards["hook"] = p
    for i, s in enumerate(script["stories"], 1):
        p = workdir / f"card_story{i}.png"
        bottom = story_card(cfg, i, len(script["stories"]), s["headline_fr"], s["source"], p)
        cards[f"story{i}"] = p
        kf = s.get("key_figure")
        if isinstance(kf, dict) and kf.get("value"):
            pat, n, _ = figure_frames(cfg, str(kf["value"]), str(kf.get("label", "")),
                                      workdir / f"fig{i}", cfg["video"]["fps"])
            figures[f"story{i}"] = (pat, n, bottom)
    logo = None
    if _logo_on(cfg):
        pat, n = logo_frames(cfg, LOGO_HOOK, workdir / "logo", cfg["video"]["fps"])
        logo = (pat, n, (cfg["video"]["width"] - LOGO_HOOK) // 2, logo_hook_y(cfg))
    p = workdir / "card_outro.png"
    outro_card(cfg, p)
    cards["outro"] = p
    part = workdir / "particles.png"
    particles(cfg, part, seed=zlib.crc32(script.get("date", "").encode()) % 1000)
    prog = workdir / "progress.png"
    prog_pad = progress_bar(cfg, prog)
    sweep = workdir / "sweep.png"
    light_sweep(cfg, sweep)
    shade = workdir / "scrim.png"
    scrim(cfg, shade)
    timer = None
    if cfg["video"].get("timer") and total:
        timer = timer_frames(cfg, total, workdir / "timer")
    return {"cards": cards, "figures": figures, "particles": part,
            "progress": (prog, prog_pad), "sweep": sweep, "logo": logo, "scrim": shade, "timer": timer}
