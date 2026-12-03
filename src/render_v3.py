"""v3 'wow' renderer — a new shot every 1.5-2.5 s, cut on spoken-word boundaries.

Frames are drawn with PIL and piped to ffmpeg (libx264 veryfast), which burns the word-pop captions and mixes
voice + beat music ducked under the voice + low-volume whoosh/pop effects.
  · shots: footage clip or photo, each with a Ken Burns move; horizontal whip (slide + motion blur, 0.25 s,
    alternating direction), every 4th cut inside a story is a zoom-punch instead
  · hook: the hook sentence in huge text, word by word, over fast cuts; the logo is a 0.5 s sting
  · story card: number slams in with a bounce, headline slides in from the left, then leaves
  · names / numbers spoken in the voice-over pop up mid-frame (count-up for numbers)
  · Chrono IA brand row + chronometer ring stay on top
"""
import math
import re
import subprocess
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import music
from .render import _esc, section_spans
from .util import ROOT, log
from .visuals import _brand, _brand_font, _fit, _font, _fmt, _parse_number, _rgb, _wrap, emblem

TR = 0.25                    # whip duration
SR = 44100
BRANDS = {"nvidia", "anthropic", "openai", "google", "amazon", "meta", "apple", "microsoft", "valve", "samsung",
          "tesla", "mistral", "claude", "gemini", "chatgpt", "deepmind", "steam", "huang", "intel", "amd", "xai",
          "spacex", "huawei", "tiktok", "youtube", "netflix", "disney", "sony", "nintendo"}


# ── timing ───────────────────────────────────────────────────
def split_shots(a: float, b: float, starts: list[float], lo: float, hi: float) -> list[tuple[float, float]]:
    """Shots of lo..hi seconds between a and b, each cut on the start of a spoken word."""
    cuts, t = [a], a
    while b - t > hi:
        top = min(t + hi, b - lo)
        if top < t + lo:
            break
        cand = [w for w in starts if t + lo <= w <= top]
        c = min(cand, key=lambda w: abs(w - (t + (lo + hi) / 2))) if cand else top
        cuts.append(c)
        t = c
    return list(zip(cuts, cuts[1:] + [b]))


ANIM_KINDS = ("code", "toggle", "lock", "chart")


def plan_shots(cfg, timeline, total, media: dict) -> list[dict]:
    """Items are used in order and never twice; once a section runs out, procedural animations fill in."""
    shots = []
    for name, a, b in section_spans(timeline, total):
        lo, hi = (cfg["v3"]["hook_min"], cfg["v3"]["hook_max"]) if name == "hook" else (cfg["v3"]["shot_min"],
                                                                                        cfg["v3"]["shot_max"])
        starts = [w["start"] for s in timeline if s["section"] == name for w in s.get("words", [])]
        items = media.get(name, [])
        for k, (s, e) in enumerate(split_shots(a, b, starts, lo, hi)):
            item = items[k] if k < len(items) else {"kind": "anim", "anim": ANIM_KINDS[len(shots) % 4]}
            shots.append({"n": len(shots), "section": name, "start": s, "end": e, "first": k == 0, "item": item,
                          "dir": 1 if len(shots) % 2 else -1,
                          "punch": k > 0 and k % 3 == 0})  # every 4th shot of a section: zoom-punch, not whip
    for i in range(1, len(shots)):  # never the same animation twice in a row
        cur, prev = shots[i]["item"].get("anim"), shots[i - 1]["item"].get("anim")
        if cur and cur == prev:
            nxt = shots[i + 1]["item"].get("anim") if i + 1 < len(shots) else None
            shots[i]["item"] = {**shots[i]["item"], "anim": next(a for a in ANIM_KINDS if a not in (cur, nxt))}
    return shots


def plan_pops(timeline, script) -> list[dict]:
    """Names and numbers worth a big pop-up: (time, text, kind). One every ≥ 2.2 s, never in the outro."""
    pops, last = [], -9.0
    card_end, seen = {}, set()   # story card (number + title) is on screen for ~3.4 s: no pop-up over it
    for seg in timeline:
        if seg["section"].startswith("story") and seg["section"] not in seen:
            seen.add(seg["section"])
            card_end[seg["section"]] = seg["start"] + 0.45 + 3.4
    for seg in timeline:
        if seg["section"] == "outro":
            continue
        words = seg.get("words", [])
        for i, w in enumerate(words):
            txt = re.sub(r"[^\w$€%°+\-−.,’' ]", "", w["w"]).strip(" .,")
            if not txt or w["start"] - last < 2.2 or w["start"] < card_end.get(seg["section"], 0):
                continue
            low = txt.lower().strip("’'")
            if re.search(r"\d", txt):
                kind = "number"
                if i + 1 < len(words) and words[i + 1]["w"].strip(".,!?") in {"%", "$", "€", "milliards", "millions",
                                                                              "dollars", "euros", "Go", "To", "Mo",
                                                                              "token", "tokens"}:
                    txt += " " + words[i + 1]["w"].strip(".,!?")
            elif low in BRANDS or (i > 0 and txt[0].isupper() and len(txt) >= 5 and txt.upper() != txt
                                   and not words[i - 1]["w"].endswith((".", "!", "?"))):
                kind = "name"
                if i + 1 < len(words) and low in {"jensen"}:
                    txt += " " + words[i + 1]["w"].strip(" .,!?")
            else:
                continue
            pops.append({"t": w["start"], "text": txt.upper() if kind == "name" else txt, "kind": kind})
            last = w["start"]
    return pops[:9]


KEY_TERMS = {"open", "source", "open-source", "open‑source", "chiffré", "chiffrées", "chiffrés", "chiffrement",
             "homomorphie", "encrypted", "ia", "l'ia", "l’ia"}


def is_key(word: str, prev: str) -> bool:
    """Brand-red caption word: numbers, company / product names, key terms."""
    w = word.strip(".,!?:;«»\"()")
    low = w.lower()
    return bool(w) and (bool(re.search(r"\d", w)) or low in BRANDS or low in KEY_TERMS
                        or (w[0].isupper() and len(w) >= 3 and bool(prev) and not prev.endswith((".", "!", "?", ":"))))


# ── easing / drawing helpers ─────────────────────────────────
def out_back(p: float) -> float:
    p = min(1.0, max(0.0, p))
    return 1 + 2.70158 * (p - 1) ** 3 + 1.70158 * (p - 1) ** 2


def smooth(p: float) -> float:
    p = min(1.0, max(0.0, p))
    return p * p * (3 - 2 * p)


def paste_c(img, layer, cx, cy, s=1.0, alpha=1.0):
    if s <= 0.03 or alpha <= 0:
        return
    w, h = max(1, int(layer.width * s)), max(1, int(layer.height * s))
    lay = layer if s == 1.0 else layer.resize((w, h), Image.BILINEAR)
    if alpha < 1:
        lay = lay.copy()
        lay.putalpha(lay.getchannel("A").point(lambda a: int(a * alpha)))
    img.paste(lay, (int(cx - w / 2), int(cy - h / 2)), lay)


def fit_brand(text: str, size: int, maxw: int):
    d = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    while size > 40:
        f = _brand_font(size)
        if d.textlength(text, font=f) <= maxw:
            return f
        size -= 6
    return _brand_font(40)


def pop_layer(cfg, text: str) -> Image.Image:
    c = cfg["video"]["colors"]
    W = cfg["video"]["width"]
    f = fit_brand(text, 170, W - 260)
    d = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    tw = d.textlength(text, font=f)
    asc, desc = f.getmetrics()
    padx, pady = 50, 26
    img = Image.new("RGBA", (int(tw + 2 * padx), asc + desc + 2 * pady), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius=34, fill=_rgb(c["accent"], 240))
    d.text((padx, pady), text, font=f, fill=(255, 255, 255, 255))
    return img


def counted(text: str, e: float) -> str:
    parsed = _parse_number(text)
    if not parsed:
        return text
    pre, num, decs, sep, post, signed = parsed
    if decs == 0 and 1900 <= num <= 2100:
        return text
    return f"{pre}{_fmt(num * e, decs, sep, signed)}{post}".strip()


def title_layers(cfg, idx: int, n: int, headline: str, source: str):
    """(number layer, headline panel layer) of a story card."""
    c, W = cfg["video"]["colors"], cfg["video"]["width"]
    num = Image.new("RGBA", (560, 250), (0, 0, 0, 0))
    d = ImageDraw.Draw(num)
    nf = _brand_font(220)
    d.text((6, -18), f"{idx:02d}", font=nf, fill=_rgb(c["accent2"]), stroke_width=4, stroke_fill=(0, 0, 0, 200))
    d.text((6 + d.textlength(f"{idx:02d}", font=nf) + 16, 120), f"/ {n:02d}", font=_brand_font(66),
           fill=(255, 255, 255, 230), stroke_width=3, stroke_fill=(0, 0, 0, 200))
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    f, lines = _fit(probe, headline, "ExtraBold", W - 2 * 110, 3, 100, 64)
    lh = int(sum(f.getmetrics()) * 1.08)
    box_h = lh * len(lines) + 70
    pan = Image.new("RGBA", (W, box_h + 90), (0, 0, 0, 0))
    d = ImageDraw.Draw(pan)
    d.rounded_rectangle((60, 0, W - 60, box_h), radius=44, fill=(10, 10, 12, 205), outline=_rgb(c["accent"], 230),
                        width=4)
    for i, line in enumerate(lines):
        d.text((110, 35 + i * lh), line, font=f, fill=(255, 255, 255, 255))
    sf = _font("SemiBold", 38)
    st = f"Source : {source}"
    sw = d.textlength(st, font=sf)
    d.rounded_rectangle((60, box_h + 18, 60 + sw + 56, box_h + 18 + 66), radius=33, fill=(0, 0, 0, 170))
    d.text((88, box_h + 28), st, font=sf, fill=_rgb(c["muted"]))
    return num, pan


def hook_text(cfg, img, words: list[dict], t: float, a: float):
    """The hook sentence in huge type; spoken words white, the current one red, the rest dim."""
    c, W, H = cfg["video"]["colors"], cfg["video"]["width"], cfg["video"]["height"]
    d = ImageDraw.Draw(img, "RGBA")
    for size in range(132, 84, -8):  # biggest type that fits in 4 lines
        f = _brand_font(size)
        lines, cur = [], []
        for w in words:
            if cur and d.textlength(" ".join(x["w"] for x in cur + [w]).upper(), font=f) > W - 150:
                lines.append(cur)
                cur = []
            cur.append(w)
        lines.append(cur)
        if len(lines) <= 4:
            break
    lh = int(sum(f.getmetrics()) * 1.0)
    slam = 1 + 0.35 * (1 - out_back((t - a) / 0.3)) if t - a < 0.3 else 1.0
    y0 = H * 0.36 - lh * len(lines) / 2
    layer = Image.new("RGBA", (W, lh * len(lines) + 40), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    for li, line in enumerate(lines):
        txt = " ".join(x["w"] for x in line).upper()
        x = (W - ld.textlength(txt, font=f)) / 2
        for w in line:
            token = w["w"].upper()
            col = (255, 255, 255, 255) if t >= w["end"] - 0.02 else (
                _rgb(c["accent2"]) if t >= w["start"] - 0.02 else (255, 255, 255, 95))
            ld.text((x, 20 + li * lh), token, font=f, fill=col, stroke_width=7, stroke_fill=(0, 0, 0, 235))
            x += ld.textlength(token + " ", font=f)
    paste_c(img, layer, W / 2, y0 + layer.height / 2, slam)


# ── procedural animations (720x1280, drawn per frame; p = 0..1 through the shot) ──
RED, DARK, GREY = (200, 16, 46), (14, 14, 17), (70, 70, 78)
CODE = ["def train(model, data):", "  for batch in data:", "    loss = model(batch)", "    loss.backward()",
        "  return model", "", "$ deploy --open-source", "> upload ✓", "> serving tokens…"]


def _mono(size):
    from PIL import ImageFont
    try:
        return ImageFont.truetype("DejaVuSansMono-Bold.ttf", size)
    except OSError:
        return _font("Bold", size)


def draw_anim(kind: str, p: float, seed: int) -> Image.Image:
    img = Image.new("RGB", (720, 1280), DARK)
    d = ImageDraw.Draw(img)
    rng = np.random.default_rng(seed)
    for _ in range(40):  # faint dots so the frame is never flat
        x, y = rng.integers(0, 720), rng.integers(0, 1280)
        d.ellipse((x, y, x + 3, y + 3), fill=(40, 40, 48))
    if kind == "code":  # code typing + blinking server lights
        f, n = _mono(30), int(p * 1.6 * sum(len(l) for l in CODE))
        for i, line in enumerate(CODE):
            shown, n = line[:max(0, n)], n - len(line)
            d.text((50, 300 + i * 52), shown, font=f, fill=RED if shown.startswith((">", "$")) else (230, 230, 235))
            if 0 < len(shown) < len(line):  # cursor on the line being typed
                x = 52 + d.textlength(shown, font=f)
                d.rectangle((x, 302 + i * 52, x + 18, 334 + i * 52), fill=RED)
        for r in range(6):  # rack
            y = 860 + r * 58
            d.rounded_rectangle((90, y, 630, y + 46), 8, fill=(28, 28, 34), outline=GREY)
            for k in range(8):
                on = (int(p * 30) + r * 3 + k * 5 + seed) % 7 < 3
                d.ellipse((120 + k * 26, y + 17, 132 + k * 26, y + 29), fill=RED if on else (50, 50, 58))
    elif kind == "toggle":  # phone: training switch turns off, then a shield closes around the profile
        d.rounded_rectangle((170, 200, 550, 1000), 50, outline=(230, 230, 235), width=8)
        d.text((215, 290), "Entraînement IA", font=_font("Bold", 34), fill=(230, 230, 235))
        e = smooth((p - 0.15) / 0.2)
        d.rounded_rectangle((230, 370, 490, 470), 50, fill=tuple(int(RED[i] * (1 - e) + GREY[i] * e) for i in range(3)))
        cx = 440 - 160 * e
        d.ellipse((cx - 42, 378, cx + 42, 462), fill=(245, 245, 248))
        d.ellipse((310, 600, 410, 700), fill=(230, 230, 235))
        d.pieslice((260, 710, 460, 910), 180, 360, fill=(230, 230, 235))
        s = smooth((p - 0.45) / 0.35)
        if s > 0:  # shield outline drawn progressively
            pts = [(360, 540), (500, 590), (490, 790), (360, 900), (230, 790), (220, 590), (360, 540)]
            d.line(pts[:max(2, int(len(pts) * s + 1))], fill=RED, width=14, joint="curve")
    elif kind == "lock":  # bits fall into a padlock that snaps shut
        f = _mono(34)
        for c in range(12):
            for r in range(8):
                y = (r * 90 + p * 900 + c * 37) % 760 + 120
                if y < 640:
                    d.text((40 + c * 56, y), "01"[(c + r + seed) % 2], font=f, fill=(90, 90, 100) if y < 560 else RED)
        close = smooth((p - 0.5) / 0.2)
        lift = int(60 * (1 - close))
        d.arc((250, 560 - lift, 470, 780 - lift), 180, 360, fill=(230, 230, 235), width=26)
        d.line((262, 670 - lift, 262, 760), fill=(230, 230, 235), width=26)
        d.line((458, 670 - lift, 458, 700 + 60 * close), fill=(230, 230, 235), width=26)
        d.rounded_rectangle((200, 740, 520, 1010), 30, fill=RED if close >= 1 else (230, 230, 235))
        d.ellipse((340, 830, 380, 870), fill=DARK)
        d.rectangle((352, 860, 368, 930), fill=DARK)
    else:  # rising chart
        for x in range(80, 680, 60):
            d.line((x, 300, x, 1000), fill=(32, 32, 38), width=2)
        vals = [0.18, 0.26, 0.24, 0.38, 0.45, 0.43, 0.6, 0.72, 0.85, 0.97]
        k = p * 1.3 * len(vals)
        for i, v in enumerate(vals):
            h = 640 * v * smooth(k - i)
            d.rectangle((90 + i * 56, 1000 - h, 130 + i * 56, 1000), fill=RED if i == len(vals) - 1 else (70, 70, 80))
        pts = [(110 + i * 56, 1000 - 640 * v - 30) for i, v in enumerate(vals) if k - i > 1]
        if len(pts) > 1:
            d.line(pts, fill=(245, 245, 248), width=8, joint="curve")
    return img


# ── backgrounds ──────────────────────────────────────────────
class Bg:
    """One shot's picture: clip frames or a photo, always moving (zoom + pan)."""
    def __init__(self, item, W, H, fps, n):
        self.W, self.H, self.n, self.proc, self.src = W, H, n, None, None
        self.item_anim = (item or {}).get("anim")
        self.kind = item["kind"] if item else None
        if self.kind == "anim":
            self.size = (720, 1280)
        elif self.kind == "clip":
            self.proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(item["path"]), "-f", "rawvideo",
                                          "-pix_fmt", "rgb24", "-s", "720x1280", "-r", str(fps), "-"],
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.size = (720, 1024)  # top 80 %: Commons clips often have subtitles burnt into the bottom
        elif item:
            img = Image.open(item["path"]).convert("RGB")
            img.thumbnail((2400, 4000))
            self.src, self.size = img, img.size
            if self.kind == "screenshot":
                self._card_setup(item.get("source", ""))
        else:  # no footage at all: moving red-black gradient, never a flat card
            col = np.linspace(0, 1, 1280)[:, None, None]
            a, b = np.array([12, 12, 14]), np.array([70, 10, 24])
            self.src = Image.fromarray(np.broadcast_to(a + (b - a) * col, (1280, 720, 3)).astype(np.uint8))
            self.size = (720, 1280)

    CARD = (60, 470, 960, 800)       # x, y, w, h of the article card on screen

    def _card_setup(self, source: str):
        """Backdrop (brand gradient + faint grid), soft shadow and rounded mask for the article card."""
        W, H = self.W, self.H
        cx, cy, cw, ch = self.CARD
        k = np.linspace(0, 1, H)[:, None, None]
        a, b = np.array([26, 26, 32]), np.array([120, 16, 40])
        bgi = Image.fromarray(np.broadcast_to(a + (b - a) * k ** 1.3, (H, W, 3)).astype(np.uint8)).convert("RGBA")
        gd = ImageDraw.Draw(bgi)
        for x in range(0, W, 90):
            gd.line((x, 0, x, H), fill=(255, 255, 255, 10))
        for y in range(0, H, 90):
            gd.line((0, y, W, y), fill=(255, 255, 255, 10))
        sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle((cx, cy + 16, cx + cw, cy + ch + 16), radius=40, fill=(0, 0, 0, 170))
        bgi.alpha_composite(sh.filter(ImageFilter.GaussianBlur(26)))
        self.backdrop = bgi
        m = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, cw - 1, ch - 1), radius=36, fill=255)
        self.mask = m
        bar = Image.new("RGBA", (cw, 64), (245, 245, 247, 255))        # browser bar on top of the page
        bd = ImageDraw.Draw(bar)
        for j, col in enumerate([(200, 16, 46), (200, 200, 205), (200, 200, 205)]):
            bd.ellipse((26 + 34 * j, 22, 44 + 34 * j, 40), fill=col)
        bf = _font("SemiBold", 28)
        label = source if len(source) <= 34 else source[:33] + "…"
        bd.rounded_rectangle((160, 12, cw - 40, 52), radius=20, fill=(228, 228, 233, 255))
        bd.text((190, 32), label, font=bf, fill=(70, 70, 78, 255), anchor="lm")
        self.bar = bar

    TINT = None   # (r, g, b) brand colour that replaces the blacks (screen blend), set from v3.bg_tint

    def frame(self, p: float, shade: Image.Image, punch: float = 1.0) -> Image.Image:
        img = self._frame(p, shade, punch)
        if Bg.TINT:
            a = np.asarray(img, dtype=np.float32)
            t = np.array(Bg.TINT, dtype=np.float32)
            img = Image.fromarray((255 - (255 - a) * (255 - t) / 255).astype(np.uint8))
        return img

    def _frame(self, p: float, shade: Image.Image, punch: float = 1.0) -> Image.Image:
        if self.kind == "screenshot":  # bright article card on a brand gradient, slow scroll + slow zoom
            cx, cy, cw_, ch_ = self.CARD
            sw, sh_ = self.size
            vh = ch_ - 64
            cw = sw / ((1.0 + 0.10 * p) * punch)
            chh = cw * vh / cw_
            x0, y0 = (sw - cw) / 2, min(max(0.0, sh_ - chh), max(0.0, sh_ * 0.22 * smooth(p)))
            page = self.src.resize((cw_, vh), Image.BILINEAR, box=(x0, y0, x0 + cw, y0 + chh)).convert("RGBA")
            card = Image.new("RGBA", (cw_, ch_), (255, 255, 255, 255))
            card.paste(self.bar, (0, 0))
            card.paste(page, (0, 64))
            out = self.backdrop.copy()
            out.paste(card, (cx, cy), self.mask)
            return out.convert("RGB")
        if self.kind == "anim":
            self.src = draw_anim(self.item_anim, p, self.n)
        if self.kind == "screenshot":  # slow scroll down the article + slow zoom in
            sw, sh = self.size
            cw = sw / ((1.0 + 0.12 * p) * punch)
            ch = cw * self.H / self.W
            x0, y0 = (sw - cw) / 2, min(sh - ch, max(0.0, sh * 0.22 * smooth(p)))
            return ImageChops.multiply(self.src.resize((self.W, self.H), Image.BILINEAR,
                                                       box=(x0, y0, x0 + cw, y0 + ch)), shade)
        if self.proc:
            raw = self.proc.stdout.read(720 * 1280 * 3)
            if len(raw) == 720 * 1280 * 3:
                self.src = Image.frombytes("RGB", (720, 1280), raw)
            elif self.src is None:
                self.src = Image.new("RGB", (720, 1280), (12, 12, 14))
        sw, sh = self.size
        bw = min(sw, sh * self.W / self.H)
        bh = bw * self.H / self.W
        z = (1.0 + 0.18 * (p if self.n % 2 else 1 - p)) * punch
        cw, ch = bw / z, bh / z
        q = (0.15 + 0.7 * p) if self.n % 4 < 2 else (0.85 - 0.7 * p)
        x0, y0 = (sw - cw) * q, (sh - ch) * (0.35 + 0.3 * q)
        img = self.src.resize((self.W, self.H), Image.BILINEAR, box=(x0, y0, x0 + cw, y0 + ch))
        return ImageChops.multiply(img, shade)

    def close(self):
        if self.proc:
            self.proc.kill()
            self.proc.wait()


def make_shade(cfg, dim: float) -> Image.Image:
    """Top/bottom darkening (text stays readable, the middle stays bright) × dim, as an RGB multiplier."""
    W, H = cfg["video"]["width"], cfg["video"]["height"]
    k = np.linspace(0, 1, H)
    top = np.clip(1 - k / 0.40, 0, 1) ** 1.25 * 0.42
    bot = np.clip((k - 0.50) / 0.50, 0, 1) ** 1.2 * 0.48
    lum = (1 - np.minimum(0.85, top + bot)) * dim
    a = (np.broadcast_to(lum[:, None], (H, W)) * 255).astype(np.uint8)
    return Image.merge("RGB", [Image.fromarray(a)] * 3)


# ── sound ────────────────────────────────────────────────────
def _wav(path: Path, x: np.ndarray):
    pcm = (np.stack([x, x], axis=1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def make_sfx(d: Path) -> dict:
    """Free, synthesised effects stored in brand/sfx/ (made once)."""
    d.mkdir(parents=True, exist_ok=True)
    if not (d / "whoosh.wav").exists():
        music.whoosh(d / "whoosh.wav", 0.4)
    t = np.arange(int(SR * 0.16)) / SR
    if not (d / "pop.wav").exists():
        _wav(d / "pop.wav", np.sin(2 * np.pi * np.cumsum(900 * np.exp(-t * 22) + 260) / SR) * np.exp(-t * 26) * 0.9)
    if not (d / "slam.wav").exists():
        t2 = np.arange(int(SR * 0.3)) / SR
        _wav(d / "slam.wav", np.sin(2 * np.pi * np.cumsum(150 * np.exp(-t2 * 14) + 45) / SR) * np.exp(-t2 * 11) * 0.95)
    return {k: d / f"{k}.wav" for k in ("whoosh", "pop", "slam")}


def _read(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32767
        return x.reshape(-1, w.getnchannels()).mean(axis=1)


def build_sfx(events: list[tuple[float, str]], sfx: dict, total: float, out: Path):
    mix = np.zeros(int(SR * (total + 1)), np.float32)
    clips = {k: _read(p) for k, p in sfx.items()}
    for t, kind in events:
        c, i = clips[kind], int(max(0, t) * SR)
        mix[i:i + len(c)] += c[:len(mix) - i]
    _wav(out, np.clip(mix, -1, 1))


def beat_music(total: float, out: Path, seed: str, bpm: int = 116):
    """Pad/arp bed from music.generate + a clear beat (kick on every beat, hat on the off-beats)."""
    music.generate(total, out, seed_text=seed, bpm=bpm)
    with wave.open(str(out)) as w:
        bed = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32).reshape(-1, 2) / 32767
    n, beat = len(bed), 60 / bpm
    drums = np.zeros(n, np.float32)
    kt = np.arange(int(SR * 0.2)) / SR
    kick = np.sin(2 * np.pi * np.cumsum(130 * np.exp(-kt * 28) + 46) / SR) * np.exp(-kt * 13)
    rng = np.random.default_rng(3)
    ht = np.arange(int(SR * 0.05)) / SR
    hat = np.diff(rng.standard_normal(len(ht) + 1)) * np.exp(-ht * 90) * 0.25
    for b in range(int((n / SR) / beat) + 1):
        i, j = int(b * beat * SR), int((b + 0.5) * beat * SR)
        drums[i:i + len(kick)] += kick[:max(0, n - i)] * 0.9
        if j < n:
            drums[j:j + len(hat)] += hat[:max(0, n - j)]
    mix = np.clip(bed * 0.7 + drums[:, None] * 0.55, -1, 1)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((mix * 32767).astype(np.int16).tobytes())


def section_gaps(timeline) -> list[tuple[float, float]]:
    """Silences where the voice moves from one section to the next."""
    segs = [s for s in timeline if s.get("words")]
    return [(a["words"][-1]["end"], b["words"][0]["start"]) for a, b in zip(segs, segs[1:])
            if a["section"] != b["section"] and b["words"][0]["start"] - a["words"][-1]["end"] > 0.15]


def boost_gaps(path: Path, gaps, rms: float = 0.1, db: float = 6.0):
    """Music at a fixed level, +db in the gaps between stories (ramped). The voice still ducks it on top."""
    with wave.open(str(path)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32).reshape(-1, 2) / 32767
    x *= rms / max(1e-6, float(np.sqrt((x ** 2).mean())))
    t = np.arange(len(x)) / SR
    env = np.zeros(len(x), np.float32)
    for a, b in gaps:
        env = np.maximum(env, np.clip(np.minimum(t - a + 0.1, b + 0.1 - t) / 0.1, 0, 1))
    x *= (1 + (10 ** (db / 20) - 1) * env)[:, None]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())


# ── render ───────────────────────────────────────────────────
def source_pill(cfg, source: str) -> Image.Image:
    """Source name highlighted in brand red, shown over the article screenshot (always fits the screen)."""
    W = cfg["video"]["width"]
    text, maxw = source.upper(), W - 220
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    f = fit_brand(text, 84, maxw)
    lines = [text]
    if probe.textlength(text, font=f) > maxw:           # still too long at the minimum size → two lines
        words = text.split()
        best = min(range(1, len(words)), key=lambda k: abs(len(" ".join(words[:k])) - len(" ".join(words[k:]))),
                   default=0) if len(words) > 1 else 0
        lines = [" ".join(words[:best]), " ".join(words[best:])] if best else [text]
        f = fit_brand(max(lines, key=len), 84, maxw)
    asc, desc = f.getmetrics()
    lh = asc + desc
    tw = max(probe.textlength(x, font=f) for x in lines)
    img = Image.new("RGBA", (int(tw + 100), int(lh * len(lines) + 50)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, img.width - 1, img.height - 1), 40, fill=_rgb(cfg["video"]["colors"]["accent"], 245))
    for k, line in enumerate(lines):
        d.text((img.width / 2, 25 + k * lh), line, font=f, fill=(255, 255, 255, 255), anchor="ma")
    return img


def hook_fact(script) -> str | None:
    """The most striking number of the episode (first story key figure) for the first 1.5 s."""
    return next((s["key_figure"]["value"] for s in script["stories"] if s.get("key_figure")), None)


def render(cfg, script, timeline, total, voice, ass, bed, sfx_wav, media, timer, outro_png, shots, pops, out):
    v = cfg["video"]
    W, H, fps = v["width"], v["height"], v["fps"]
    c = v["colors"]
    n_stories = len(script["stories"])
    spans = {n: (a, b) for n, a, b in section_spans(timeline, total)}
    hook_words = [w for s in timeline if s["section"] == "hook" for w in s.get("words", [])]
    titles = {f"story{i}": title_layers(cfg, i, n_stories, s["headline_fr"], s["source"])
              for i, s in enumerate(script["stories"], 1)}
    outro = Image.open(outro_png).convert("RGBA")
    brand = Image.new("RGBA", (W, 340), (0, 0, 0, 0))
    _brand(ImageDraw.Draw(brand), cfg, brand)
    chip_f = _font("Bold", 34)
    Bg.TINT = tuple(cfg["v3"]["bg_tint"]) if cfg["v3"].get("bg_tint") else None
    shades = {d: make_shade(cfg, d) for d in (1.0, 0.5)}
    pop_imgs = {i: pop_layer(cfg, p["text"]) for i, p in enumerate(pops) if p["kind"] == "name"}
    pills = {s["item"]["source"]: source_pill(cfg, s["item"]["source"]) for s in shots
             if s["item"]["kind"] == "screenshot"}
    fact = hook_fact(script) if cfg["v3"].get("hook_fact", True) else None
    fact_f = fit_brand(fact.upper(), 330, W - 120) if fact else None
    fact_story = next((s for s in script["stories"] if s.get("key_figure")), None)
    tm_pat, tm_n, tm_x, tm_y = timer
    tm_cache = [-1, None]

    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps),
           "-i", "-", "-i", str(voice), "-stream_loop", "-1", "-i", str(bed), "-i", str(sfx_wav), "-filter_complex",
           f"[0:v]ass='{_esc(ass)}':fontsdir='{_esc(ROOT / 'assets' / 'fonts')}'[v];"
           "[1:a]aformat=channel_layouts=stereo,asplit[vo][key];"
           "[2:a]aformat=channel_layouts=stereo,aresample=48000[mu];"
           "[mu][key]sidechaincompress=threshold=0.03:ratio=8:attack=15:release=300[duck];"
           "[3:a]aformat=channel_layouts=stereo,aresample=48000,volume=0.4[fx];"
           "[vo][duck][fx]amix=inputs=3:duration=first:normalize=0,alimiter=limit=0.95[a]",
           "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}", "-c:v", "libx264", "-preset", "veryfast",
           "-crf", str(v["crf"]), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
           str(out)]
    log.info("rendering %d shots, %d pop-ups, %.1fs", len(shots), len(pops), total)
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    bgs: dict[int, Bg] = {}

    def bg(i):
        if i not in bgs:
            bgs[i] = Bg(shots[i]["item"], W, H, fps, shots[i]["n"])
        return bgs[i]

    def shot_img(i, t, punch=1.0):
        s = shots[i]
        nxt = shots[i + 1]["start"] + TR if i + 1 < len(shots) else total
        p = (t - s["start"]) / max(0.1, nxt - s["start"])
        dim = 0.5 if s["section"] == "outro" else 1.0
        img = bg(i).frame(min(1.0, max(0.0, p)), shades[dim], punch).convert("RGBA")
        sec = s["section"]
        a, _ = spans[sec]
        if sec == "hook" and fact and t < 1.5:  # first 1.5 s: the most surprising number, huge
            d = ImageDraw.Draw(img)
            slam = 1 + 0.5 * (1 - out_back(t / 0.3))
            lay = Image.new("RGBA", (W, 560), (0, 0, 0, 0))
            ld = ImageDraw.Draw(lay)
            ld.text((W / 2, 250), fact.upper(), font=fact_f, fill=_rgb(c["accent2"]), anchor="mm", stroke_width=10,
                    stroke_fill=(0, 0, 0, 235))
            sub = fit_brand(fact_story["headline_fr"].upper(), 64, W - 140)
            ld.text((W / 2, 470), fact_story["headline_fr"].upper(), font=sub, fill=(255, 255, 255, 255), anchor="mm",
                    stroke_width=5, stroke_fill=(0, 0, 0, 235))
            paste_c(img, lay, W / 2, H * 0.40, slam)
        elif sec == "hook":
            hook_text(cfg, img, hook_words, t, a)
        elif sec == "outro":
            e = smooth((t - a) / 0.35)
            base = tuple(int(x * 0.42) for x in (Bg.TINT or (30, 30, 36)))   # solid plate: the CTA stays readable
            img.alpha_composite(Image.new("RGBA", img.size, base + (int(236 * e),)))
            img.alpha_composite(outro, (0, int((1 - e) * 120)))
        else:
            num, pan = titles[sec]
            t0 = a + TR
            lt = t - t0
            if lt < 3.3:
                paste_c(img, num, 70 + num.width / 2, 365 + num.height / 2, 3 - 2 * out_back(lt / 0.45),
                        min(1.0, max(0.0, lt / 0.12 + 0.02)) if lt < 3.0 else max(0.0, (3.3 - lt) / 0.3))
                ex = 0 if lt < 3.0 else -int(W * smooth((lt - 3.0) / 0.3))
                if lt >= 0.12:
                    img.alpha_composite(pan, (ex - int(W * (1 - smooth((lt - 0.12) / 0.35))), 640))
            else:  # small chip keeps the story number on screen
                d = ImageDraw.Draw(img)
                label = f"{sec[5:].zfill(2)}/{n_stories:02d}  ·  {script['stories'][int(sec[5:]) - 1]['source']}"
                while d.textlength(label, font=chip_f) > 700 and len(label) > 12:
                    label = label[:-2].rstrip(" ,.·") + "…" if not label.endswith("…") else label[:-2] + "…"
                tw = d.textlength(label, font=chip_f)
                d.rounded_rectangle((70, 262, 70 + tw + 44, 262 + 58), radius=29, fill=(0, 0, 0, 165))
                d.text((92, 270), label, font=chip_f, fill=(255, 255, 255, 235))
        if s["item"]["kind"] == "screenshot":  # source name pops in over the article
            lt = t - s["start"] - 0.3
            if lt > 0 and not (sec.startswith("story") and t < spans[sec][0] + TR + 3.4):
                paste_c(img, pills[s["item"]["source"]], W / 2, 820, out_back(lt / 0.3))
        return img

    n_total = int(total * fps)
    cur = -1
    for n in range(n_total):
        t = n / fps
        i = max(k for k, s in enumerate(shots) if s["start"] <= t + 1e-9)
        for k in [k for k in bgs if k < i - 1]:
            bgs.pop(k).close()
        s = shots[i]
        lt = t - s["start"]
        if i and lt < TR and not s["punch"]:
            e = smooth(lt / TR)
            a_img, b_img = shot_img(i - 1, t), shot_img(i, t)
            canvas = Image.new("RGBA", (W, H))
            d = s["dir"]
            canvas.paste(a_img, (-d * int(e * W), 0))
            canvas.paste(b_img, (d * int((1 - e) * W), 0))
            blur = int(70 * math.sin(math.pi * lt / TR))
            if blur > 4:  # horizontal motion blur
                canvas = Image.blend(Image.blend(ImageChops.offset(canvas, blur, 0), ImageChops.offset(canvas, -blur, 0),
                                                 0.5), canvas, 0.45)
            img = canvas
        elif i and lt < 0.22 and s["punch"]:
            e = out_back(lt / 0.22) if lt < 0.22 else 1
            img = shot_img(i, t, punch=1 + 0.35 * (1 - min(1.0, lt / 0.22)))
            if lt < 0.08:  # flash
                img = Image.blend(img, Image.new("RGBA", img.size, (255, 255, 255, 255)), 0.55 * (1 - lt / 0.08))
        else:
            img = shot_img(i, t)
        # name / number pop-ups mid-frame
        for k, p in enumerate(pops):
            pt = t - p["t"]
            if 0 <= pt < 1.15:
                al = 1.0 if pt < 0.95 else (1.15 - pt) / 0.2
                if p["kind"] == "name":
                    paste_c(img, pop_imgs[k], W / 2, 1130, out_back(pt / 0.32), al)
                else:
                    paste_c(img, pop_layer(cfg, counted(p["text"], 1 - (1 - min(1.0, pt / 0.55)) ** 3)),
                            W / 2, 1130, out_back(pt / 0.3), al)
        # brand row (after the 0.5 s logo sting) + chronometer ring
        if t >= 0.5:
            img.alpha_composite(brand, (0, 0))
        else:
            paste_c(img, emblem(cfg, 230), W / 2, 330, out_back(t / 0.22), 1.0 if t < 0.38 else (0.5 - t) / 0.12)
        d = ImageDraw.Draw(img, "RGBA")  # thin progress bar along the very top
        d.rectangle((0, 0, W, 9), fill=(255, 255, 255, 60))
        d.rectangle((0, 0, int(W * t / total), 9), fill=_rgb(c["accent"]))
        ti = min(tm_n - 1, int(t * 10))
        if ti != tm_cache[0]:
            tm_cache[:] = [ti, Image.open(str(tm_pat) % ti).convert("RGBA")]
        img.alpha_composite(tm_cache[1], (tm_x, tm_y))
        enc.stdin.write(img.convert("RGB").tobytes())
    for b in bgs.values():
        b.close()
    enc.stdin.close()
    if enc.wait():
        raise RuntimeError(f"ffmpeg failed ({enc.returncode})")
