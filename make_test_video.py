#!/usr/bin/env python3
"""One-off test video: "Transforme tes cours en podcast" (NotebookLM tutorial).

Built on top of the existing v3 pipeline's conventions (ffmpeg layer compositing,
ASS karaoke subtitles, PIL title cards, local music generator) but with its own
bright/vivid visual style instead of the daily news pipeline's dark theme, since
this is a one-off test video, not a change to run_daily.py / src/*.

Voice: local, offline, free (espeak-ng + mbrola-fr1, a male French voice).
The existing pipeline's edge-tts (cloud) is unreachable from this sandbox's
network policy (WebSocket upgrades are not proxied), so this script uses the
fully local mbrola voice instead to honor "local resources only / male French
voice" without changing src/tts.py.

Usage:
    python3 make_test_video.py
"""
import math
import shutil
import subprocess
import wave
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from src.music import generate as gen_music
from src.util import ROOT, duration, log, run

import logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")

# ── geometry / timing ────────────────────────────────────────────────
W, H, FPS, CRF = 1080, 1920, 30, 20
MAX_TOTAL = 40.0
RATE = 24000  # TTS working sample rate (Hz, mono)
FADE = 0.3

OUT_DIR = ROOT / "output"
WORK = OUT_DIR / "_work_notebooklm"
FONTS = ROOT / "assets" / "fonts"

# ── bright / light / vivid palette (not the dark news theme) ───────────
BG_GRADIENT = ["0xFFFFFF", "0xE8DBFF", "0xFFD9ED", "0xD2F3FF"]  # white/lavender/pink/cyan
INK = "#17162B"       # near-navy text, for contrast on light bg
MUTED = "#6B6880"
PURPLE = "#7C3AED"
PINK = "#FF2D96"
CYAN = "#06B6D4"
AMBER = "#FFB020"
CARD_BG = (255, 255, 255, 245)

# ── script (exact, French) ──────────────────────────────────────────
LINES = [
    "Transforme tes cours en podcast. Gratuitement.",
    "Ouvre NotebookLM, l'outil gratuit de Google.",
    "Ajoute tes sources : PDF, notes, liens ou vidéos YouTube.",
    "Clique sur Résumé audio.",
    "En quelques minutes, deux voix discutent de ton cours, comme dans un vrai podcast.",
    "Tu peux aussi poser des questions sur tes documents.",
    "Écoute-le dans le bus, avant l'examen.",
    "Enregistre cette vidéo et essaie dès ce soir.",
]

# words/phrases to highlight in the subtitles, per line (checked case-insensitively)
KEYWORDS = [
    ["podcast", "Gratuitement"],
    ["NotebookLM", "gratuit"],
    ["sources", "PDF", "notes", "liens", "YouTube"],
    ["Résumé audio"],
    ["deux voix", "podcast"],
    ["questions"],
    ["bus", "l'examen"],
    ["Enregistre", "essaie"],
]


# ════════════════════════════════════════════════════════════════════
# 1. Voice-over — local, offline, male French voice (espeak-ng + mbrola-fr1)
# ════════════════════════════════════════════════════════════════════

def _synth_line(text: str, dst: Path):
    raw = dst.with_suffix(".raw.wav")
    run(["espeak-ng", "-v", "mb-fr1", "-s", "148", "-p", "48", "-a", "190", text, "-w", str(raw)])
    # trim leading/trailing silence, resample to our working rate (mirrors src/tts.py's _to_wav)
    run(["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-af",
         "silenceremove=start_periods=1:start_threshold=-50dB,areverse,"
         "silenceremove=start_periods=1:start_threshold=-50dB,areverse",
         "-ac", "1", "-ar", str(RATE), "-sample_fmt", "s16", str(dst)])
    raw.unlink(missing_ok=True)


def build_voiceover(workdir: Path):
    """Returns (voice.wav, timeline[{text,start,end}], total_seconds)."""
    clips = workdir / "clips"
    clips.mkdir(parents=True, exist_ok=True)

    lead, tail = 0.3, 0.7
    # extra pause after line 4 ("Clique sur Résumé audio") lets the progress-bar
    # shot breathe, and matches the next line's "en quelques minutes" beat
    gaps = {3: 1.3}
    timeline, frames, t = [], [b"\x00\x00" * int(RATE * lead)], lead
    for i, text in enumerate(LINES):
        if i > 0:
            gap = gaps.get(i - 1, 0.55)
            frames.append(b"\x00\x00" * int(RATE * gap))
            t += gap
        wav = clips / f"{i:02d}.wav"
        _synth_line(text, wav)
        with wave.open(str(wav)) as wf:
            data = wf.readframes(wf.getnframes())
        d = len(data) / 2 / RATE
        frames.append(data)
        timeline.append({"text": text, "start": t, "end": t + d})
        t += d
    frames.append(b"\x00\x00" * int(RATE * tail))
    t += tail

    raw = workdir / "voice_raw.wav"
    with wave.open(str(raw), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(RATE)
        wf.writeframes(b"".join(frames))

    speed = 1.0
    if t > MAX_TOTAL:
        speed = t / MAX_TOTAL
        log.info("voice %.1fs > %.1fs -> speeding up x%.3f", t, MAX_TOTAL, speed)
        for seg in timeline:
            seg["start"] /= speed; seg["end"] /= speed
        t /= speed

    out = workdir / "voice.wav"
    run(["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-af",
         f"atempo={speed:.4f},loudnorm=I=-14:TP=-1.5:LRA=11",
         "-ar", "48000", "-ac", "2", str(out)])
    raw.unlink(missing_ok=True)
    total = max(t, duration(out))
    log.info("voice-over %.1fs (mbrola-fr1, offline)", total)
    return out, timeline, total


# ════════════════════════════════════════════════════════════════════
# 2. French subtitles — dynamic karaoke reveal + keyword highlight
# ════════════════════════════════════════════════════════════════════

def _ass_time(t: float) -> str:
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _wrap_line(text: str, max_chars=30, max_lines=2) -> list[str]:
    import textwrap
    lines = textwrap.wrap(text, max_chars, break_long_words=False)
    if len(lines) <= max_lines:
        return lines
    words = text.split()
    per = -(-len(words) // max_lines)
    return [" ".join(words[i:i + per]) for i in range(0, len(words), per)]


def build_ass(timeline, path: Path):
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,Inter,60,&H002B1917&,&H00AD3C7C&,&H20FFFFFF&,&H20FFFFFF&,-1,0,0,0,100,100,0,0,3,18,0,2,70,70,360,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    # chip behind the subtitle (box) is drawn by the video layer itself (see render),
    # here we only build the karaoke text with keyword color overrides.
    DEFAULT_1C, DEFAULT_2C = r"\1c&H002B1917&", r"\2c&H00AD3C7C&"   # ink / vivid purple
    KW_1C, KW_2C = r"\1c&H00962DFF&", r"\2c&H00009EFF&"             # pink / amber (BGR order)

    events = []
    for seg, kws in zip(timeline, KEYWORDS):
        kws_low = [k.lower() for k in kws]
        sub_lines = _wrap_line(seg["text"])
        words = [(w, li) for li, line in enumerate(sub_lines) for w in line.split()]
        dur_cs = max(1, int(round((seg["end"] - seg["start"]) * 100 * 0.94)))
        weights = [len(w) + 2 for w, _ in words]
        tot_w = sum(weights) or 1
        parts, prev_line, used = [], 0, 0
        for k, ((w, li), wt) in enumerate(zip(words, weights)):
            cs = dur_cs - used if k == len(words) - 1 else max(1, round(dur_cs * wt / tot_w))
            used += cs
            sep = r"\N" if li != prev_line else (" " if parts else "")
            bare = w.strip(".,;:!?»«\"'").lower()
            is_kw = any(bare == kw or bare in kw.split() for kw in kws_low)
            if is_kw:
                parts.append(f"{sep}{{\\k{cs}{KW_1C}{KW_2C}}}{w}{{{DEFAULT_1C}{DEFAULT_2C}}}")
            else:
                parts.append(f"{sep}{{\\k{cs}}}{w}")
            prev_line = li
        anim = r"{\fad(60,60)\t(0,100,\fscx106\fscy106)\t(100,200,\fscx100\fscy100)}"
        events.append(f"Dialogue: 0,{_ass_time(seg['start'])},{_ass_time(seg['end'])},Sub,,0,0,0,,"
                      f"{anim}{{{DEFAULT_1C}{DEFAULT_2C}}}{''.join(parts)}")
    path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")


# ════════════════════════════════════════════════════════════════════
# 3. Shot cards — bright "app window" mockups, PIL-drawn (no external assets)
# ════════════════════════════════════════════════════════════════════

def _font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / f"Inter-{weight}.otf"), size)


def _rgb(hex_color: str, alpha: int = 255):
    h = hex_color.lstrip("#")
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


def _center_text(d, y, text, font, fill, max_w=W - 140):
    for line in _wrap(d, text, font, max_w):
        w = d.textlength(line, font=font)
        d.text(((W - w) / 2, y), line, font=font, fill=fill)
        y += font.getmetrics()[0] + font.getmetrics()[1] + 10
    return y


def _glow(img, xy, r, color, alpha=130, blur=120):
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x, y = xy
    d.ellipse((x - r, y - r, x + r, y + r), fill=_rgb(color, alpha))
    layer = layer.filter(ImageFilter.GaussianBlur(blur))
    img.alpha_composite(layer)


def _base(seed_glow=((0.25, 0.22, PURPLE), (0.8, 0.5, PINK))):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for fx, fy, col in seed_glow:
        _glow(img, (W * fx, H * fy), 360, col, alpha=70)
    return img


def _app_window(img, title: str, y0=460, y1=1460):
    """Draws a bright rounded browser/app window mockup; returns its ImageDraw and body box."""
    d = ImageDraw.Draw(img)
    x0, x1 = 64, W - 64
    d.rounded_rectangle((x0 + 6, y0 + 14, x1 + 6, y1 + 14), radius=46, fill=(20, 10, 40, 40))  # shadow
    d.rounded_rectangle((x0, y0, x1, y1), radius=46, fill=CARD_BG, outline=_rgb(PURPLE, 60), width=2)
    # top chrome bar
    bar_h = 118
    d.rounded_rectangle((x0, y0, x1, y0 + bar_h), radius=46, fill=_rgb(PURPLE))
    d.rectangle((x0, y0 + bar_h - 46, x1, y0 + bar_h), fill=_rgb(PURPLE))
    for i, c in enumerate((PINK, AMBER, CYAN)):
        d.ellipse((x0 + 36 + i * 46, y0 + bar_h / 2 - 12, x0 + 36 + i * 46 + 24, y0 + bar_h / 2 + 12), fill=_rgb(c))
    pill_font = _font("SemiBold", 30)
    pw = d.textlength(title, font=pill_font)
    px = x0 + (x1 - x0) / 2 - pw / 2 - 26
    d.rounded_rectangle((px, y0 + 32, px + pw + 52, y0 + bar_h - 32), radius=27, fill=(255, 255, 255, 235))
    d.text((px + 26, y0 + 42), title, font=pill_font, fill=_rgb(INK))
    return d, (x0 + 40, y0 + bar_h + 30, x1 - 40, y1 - 40)


def _badge_g(img, cx, cy, r=46):
    d = ImageDraw.Draw(img)
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=_rgb(CYAN))
    f = _font("Black", int(r * 1.1))
    w = d.textlength("G", font=f)
    d.text((cx - w / 2, cy - r * 0.62), "G", font=f, fill=(255, 255, 255, 255))


def _tile(d, x, y, w, h, label, draw_icon, color):
    d.rounded_rectangle((x, y, x + w, y + h), radius=28, fill=_rgb(color, 28), outline=_rgb(color, 160), width=3)
    draw_icon(d, x + w / 2, y + h * 0.38, color)
    f = _font("Bold", 34)
    tw = d.textlength(label, font=f)
    d.text((x + w / 2 - tw / 2, y + h * 0.68), label, font=f, fill=_rgb(INK))


def _icon_pdf(d, cx, cy, color):
    d.rounded_rectangle((cx - 34, cy - 40, cx + 34, cy + 40), radius=10, fill=_rgb(color))
    f = _font("Black", 24)
    d.text((cx - 24, cy - 13), "PDF", font=f, fill=(255, 255, 255, 255))


def _icon_notes(d, cx, cy, color):
    for i in range(3):
        d.rounded_rectangle((cx - 36, cy - 28 + i * 24, cx + 36 - i * 14, cy - 12 + i * 24), radius=6, fill=_rgb(color))


def _icon_link(d, cx, cy, color):
    d.rounded_rectangle((cx - 40, cy - 16, cx - 2, cy + 16), radius=16, outline=_rgb(color), width=7)
    d.rounded_rectangle((cx + 2, cy - 16, cx + 40, cy + 16), radius=16, outline=_rgb(color), width=7)


def _icon_play(d, cx, cy, color):
    d.rounded_rectangle((cx - 40, cy - 28, cx + 40, cy + 28), radius=12, fill=_rgb(color))
    d.polygon([(cx - 12, cy - 16), (cx - 12, cy + 16), (cx + 16, cy)], fill=(255, 255, 255, 255))


def shot1_hook(path: Path):
    img = _base()
    d = ImageDraw.Draw(img)
    # abstract podcast glyph: two overlapping "sound" circles
    d.ellipse((W / 2 - 170, 300, W / 2 - 10, 460), fill=_rgb(PURPLE, 210))
    d.ellipse((W / 2 + 10, 300, W / 2 + 170, 460), fill=_rgb(PINK, 210))
    for i, r in enumerate((60, 95, 130)):
        d.arc((W / 2 - r, 380 - r * 0.5, W / 2 + r, 380 + r * 0.5), 300, 60, fill=_rgb(CYAN, 220 - i * 40), width=8)
    y = _center_text(d, 760, "Transforme tes cours", _font("Black", 96), _rgb(INK))
    y = _center_text(d, y + 10, "en PODCAST.", _font("Black", 96), _rgb(PURPLE))
    f2 = _font("ExtraBold", 108)
    w2 = d.textlength("GRATUITEMENT.", font=f2)
    d.rounded_rectangle((W / 2 - w2 / 2 - 34, y + 60, W / 2 + w2 / 2 + 34, y + 60 + 150), radius=36, fill=_rgb(PINK))
    d.text((W / 2 - w2 / 2, y + 95), "GRATUITEMENT.", font=f2, fill=(255, 255, 255, 255))
    img.save(path)


def shot2_open(path: Path):
    img = _base(((0.3, 0.2, CYAN), (0.75, 0.55, PURPLE)))
    _center_text(ImageDraw.Draw(img), 300, "Ouvre NotebookLM", _font("ExtraBold", 66), _rgb(INK))
    d, (bx0, by0, bx1, by1) = _app_window(img, "notebooklm.google.com")
    _badge_g(img, bx1 - 70, by0 + 70)
    f = _font("Black", 92)
    _center_text(ImageDraw.Draw(img), by0 + 220, "NotebookLM", f, _rgb(PURPLE))
    f2 = _font("SemiBold", 46)
    _center_text(ImageDraw.Draw(img), by0 + 360, "L'outil gratuit de Google", f2, _rgb(MUTED))
    d2 = ImageDraw.Draw(img)
    f3 = _font("Bold", 40)
    w3 = d2.textlength("100% GRATUIT", font=f3)
    d2.rounded_rectangle((W / 2 - w3 / 2 - 30, by0 + 470, W / 2 + w3 / 2 + 30, by0 + 470 + 92), radius=46, fill=_rgb(CYAN))
    d2.text((W / 2 - w3 / 2, by0 + 495), "100% GRATUIT", font=f3, fill=(255, 255, 255, 255))
    img.save(path)


def shot3_sources(path: Path):
    img = _base(((0.25, 0.25, PINK), (0.78, 0.6, CYAN)))
    _center_text(ImageDraw.Draw(img), 300, "Ajoute tes sources", _font("ExtraBold", 66), _rgb(INK))
    d, (bx0, by0, bx1, by1) = _app_window(img, "Mes sources")
    gw, gh, gap = (bx1 - bx0 - 30) / 2, 230, 30
    tiles = [("PDF", _icon_pdf, PURPLE), ("Notes", _icon_notes, PINK),
             ("Liens", _icon_link, CYAN), ("YouTube", _icon_play, AMBER)]
    for i, (label, icon, col) in enumerate(tiles):
        tx = bx0 + (i % 2) * (gw + 30)
        ty = by0 + (i // 2) * (gh + gap)
        _tile(d, tx, ty, gw, gh, label, icon, col)
    img.save(path)


def shot4_progress(path: Path, pct: float):
    img = _base(((0.3, 0.25, AMBER), (0.7, 0.55, PURPLE)))
    _center_text(ImageDraw.Draw(img), 300, "Clique sur « Résumé audio »", _font("ExtraBold", 58), _rgb(INK))
    d, (bx0, by0, bx1, by1) = _app_window(img, "Résumé audio")
    f = _font("ExtraBold", 54)
    label = "Résumé audio"
    tw = d.textlength(label, font=f)
    bw, bh = tw + 160, 150
    bx = bx0 + (bx1 - bx0) / 2 - bw / 2
    by = by0 + 60
    d.rounded_rectangle((bx, by, bx + bw, by + bh), radius=bh / 2, fill=_rgb(PURPLE))
    d.ellipse((bx + bw - 70, by + bh / 2 - 28, bx + bw - 14, by + bh / 2 + 28), fill=(255, 255, 255, 255))
    d.polygon([(bx + bw - 54, by + bh / 2 - 14), (bx + bw - 54, by + bh / 2 + 14), (bx + bw - 30, by + bh / 2)],
              fill=_rgb(PURPLE))
    d.text((bx + 60, by + bh / 2 - 30), label, font=f, fill=(255, 255, 255, 255))
    gy = by + bh + 110
    f2 = _font("SemiBold", 42)
    _center_text(d, gy, "Génération en cours…", f2, _rgb(MUTED))
    track_y = gy + 110
    d.rounded_rectangle((bx0, track_y, bx1, track_y + 48), radius=24, fill=_rgb(MUTED, 40))
    fill_w = (bx1 - bx0) * max(0.02, min(1.0, pct))
    d.rounded_rectangle((bx0, track_y, bx0 + fill_w, track_y + 48), radius=24, fill=_rgb(CYAN))
    f3 = _font("Black", 44)
    pct_txt = f"{int(pct * 100)}%"
    d.text((bx1 - d.textlength(pct_txt, font=f3) - 4, track_y + 60), pct_txt, font=f3, fill=_rgb(PURPLE))
    img.save(path)


def _waveform(d, cx, cy, color_rgba, seed, active):
    """color_rgba: an already-resolved (r,g,b,a) tuple."""
    rnd = [0.4, 0.9, 0.6, 1.0, 0.5, 0.8, 0.45, 0.95, 0.55][seed:] + [0.4, 0.9, 0.6, 1.0, 0.5, 0.8, 0.45, 0.95, 0.55]
    n = 9
    for i in range(n):
        h = 70 * rnd[i] * (1.0 if active else 0.55)
        x = cx - (n * 22) / 2 + i * 22
        d.rounded_rectangle((x, cy - h / 2, x + 12, cy + h / 2), radius=6, fill=color_rgba)


def shot5_two_voices(path: Path, active: str):
    img = _base(((0.25, 0.25, PURPLE), (0.78, 0.55, PINK)))
    _center_text(ImageDraw.Draw(img), 260, "Deux voix discutent", _font("ExtraBold", 66), _rgb(INK))
    d, (bx0, by0, bx1, by1) = _app_window(img, "Épisode généré")
    cw = (bx1 - bx0 - 30) / 2
    for i, (name, col) in enumerate((("Voix A", PURPLE), ("Voix B", PINK))):
        is_on = (active == name)
        cx0 = bx0 + i * (cw + 30)
        d.rounded_rectangle((cx0, by0, cx0 + cw, by0 + 520), radius=32,
                            fill=_rgb(col, 235 if is_on else 70))
        f = _font("Bold", 38)
        tc = (255, 255, 255, 255) if is_on else _rgb(col)
        tw = d.textlength(name, font=f)
        d.text((cx0 + cw / 2 - tw / 2, by0 + 40), name, font=f, fill=tc)
        _waveform(d, cx0 + cw / 2, by0 + 300, (255, 255, 255, 255) if is_on else _rgb(col), i * 2, is_on)
    f2 = _font("SemiBold", 42)
    _center_text(d, by0 + 580, "Comme dans un vrai podcast", f2, _rgb(MUTED))
    img.save(path)


def shot6_questions(path: Path):
    img = _base(((0.25, 0.2, CYAN), (0.75, 0.6, PURPLE)))
    _center_text(ImageDraw.Draw(img), 280, "Pose tes questions", _font("ExtraBold", 66), _rgb(INK))
    d, (bx0, by0, bx1, by1) = _app_window(img, "Questions / Réponses")
    f = _font("SemiBold", 38)
    qw = bx1 - bx0 - 160
    d.rounded_rectangle((bx1 - qw, by0, bx1, by0 + 150), radius=28, fill=_rgb(MUTED, 50))
    d.text((bx1 - qw + 28, by0 + 50), "Explique le chapitre 3 ?", font=f, fill=_rgb(INK))
    ay = by0 + 200
    d.rounded_rectangle((bx0, ay, bx0 + qw, ay + 220), radius=28, fill=_rgb(PURPLE, 230))
    for i in range(3):
        bar_w = [360, 300, 230][i]
        d.rounded_rectangle((bx0 + 28, ay + 36 + i * 54, bx0 + 28 + bar_w, ay + 70 + i * 54), radius=10,
                            fill=(255, 255, 255, 230))
    f2 = _font("SemiBold", 42)
    _center_text(d, ay + 280, "Réponses basées sur TES documents", f2, _rgb(MUTED))
    img.save(path)


def _icon_bus(d, cx, cy, color):
    d.rounded_rectangle((cx - 60, cy - 36, cx + 60, cy + 30), radius=16, fill=_rgb(color))
    d.rectangle((cx - 48, cy - 24, cx + 48, cy + 2), fill=(255, 255, 255, 255))
    d.ellipse((cx - 44, cy + 20, cx - 16, cy + 48), fill=_rgb(INK))
    d.ellipse((cx + 16, cy + 20, cx + 44, cy + 48), fill=_rgb(INK))


def _icon_headphones(d, cx, cy, color):
    d.arc((cx - 50, cy - 50, cx + 50, cy + 50), 180, 360, fill=_rgb(color), width=14)
    d.rounded_rectangle((cx - 60, cy - 10, cx - 30, cy + 40), radius=12, fill=_rgb(color))
    d.rounded_rectangle((cx + 30, cy - 10, cx + 60, cy + 40), radius=12, fill=_rgb(color))


def _icon_clock(d, cx, cy, color):
    d.ellipse((cx - 50, cy - 50, cx + 50, cy + 50), outline=_rgb(color), width=10)
    d.line((cx, cy, cx, cy - 32), fill=_rgb(color), width=8)
    d.line((cx, cy, cx + 24, cy + 6), fill=_rgb(color), width=8)


def shot7_anywhere(path: Path):
    img = _base(((0.25, 0.25, AMBER), (0.78, 0.6, CYAN)))
    _center_text(ImageDraw.Draw(img), 420, "Écoute-le partout", _font("ExtraBold", 66), _rgb(INK))
    d, (bx0, by0, bx1, by1) = _app_window(img, "Hors ligne, sans écran", y0=620, y1=1360)
    gw = (bx1 - bx0 - 60) / 3
    tiles = [("Bus", _icon_bus, PURPLE), ("Écouteurs", _icon_headphones, PINK), ("Avant l'examen", _icon_clock, CYAN)]
    for i, (label, icon, col) in enumerate(tiles):
        tx = bx0 + i * (gw + 30)
        _tile(d, tx, by0, gw, by1 - by0 - 80, label, icon, col)
    img.save(path)


def _icon_bookmark(d, cx, cy, color, scale=1.0):
    w, h = 90 * scale, 130 * scale
    pts = [(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2), (cx + w / 2, cy + h / 2),
           (cx, cy + h / 2 - 34 * scale), (cx - w / 2, cy + h / 2)]
    d.polygon(pts, fill=_rgb(color))


def shot8_cta(path: Path):
    img = _base(((0.3, 0.25, PINK), (0.72, 0.55, PURPLE)))
    d = ImageDraw.Draw(img)
    _icon_bookmark(d, W / 2, 420, PURPLE, 1.6)
    y = _center_text(d, 600, "Enregistre cette vidéo", _font("Black", 86), _rgb(INK))
    f2 = _font("ExtraBold", 88)
    w2 = d.textlength("Essaie dès ce soir !", font=f2)
    d.rounded_rectangle((W / 2 - w2 / 2 - 34, y + 50, W / 2 + w2 / 2 + 34, y + 50 + 130), radius=36, fill=_rgb(PINK))
    d.text((W / 2 - w2 / 2, y + 78), "Essaie dès ce soir !", font=f2, fill=(255, 255, 255, 255))
    _badge_g(img, W / 2 - 90, y + 330)
    f3 = _font("Bold", 44)
    d.text((W / 2 - 30, y + 300), "NotebookLM · Google", font=f3, fill=_rgb(MUTED))
    img.save(path)


# ════════════════════════════════════════════════════════════════════
# 4. Assembly (ffmpeg): light gradient bg + zooming shot cards + top
#    progress bar + karaoke subtitles, voice + soft generated music.
# ════════════════════════════════════════════════════════════════════

def section_spans(timeline, total):
    spans = []
    for i, seg in enumerate(timeline):
        a = 0.0 if i == 0 else seg["start"] - 0.12
        b = total if i == len(timeline) - 1 else timeline[i + 1]["start"] - 0.12
        spans.append((a, max(a + 0.3, b)))
    return spans


def _esc(p: Path) -> str:
    return str(p).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace(",", "\\,")


def assemble(cards_by_shot, timeline, total, voice, ass, music, out):
    spans = section_spans(timeline, total)
    inputs, idx = [], 0

    def add(*args):
        nonlocal idx
        inputs.extend(args)
        idx += 1
        return idx - 1

    bg = add("-f", "lavfi", "-i",
              f"gradients=s={W}x{H}:r={FPS}:d={total:.3f}:speed=0.01:type=linear:n={len(BG_GRADIENT)}:"
              + ":".join(f"c{i}={c}" for i, c in enumerate(BG_GRADIENT)))
    f = [f"[{bg}:v]format=yuv420p[L0]"]
    last = "L0"

    def overlay(src_label, a, b, x="0", y="0"):
        nonlocal last
        out_l = f"L{len(f)}"
        f.append(f"[{last}][{src_label}]overlay=x={x}:y={y}:eof_action=pass:"
                 f"enable='between(t,{a:.3f},{b:.3f})'[{out_l}]")
        last = out_l

    for shot_i, (a, b) in enumerate(spans):
        sub_cards = cards_by_shot[shot_i]  # list of (card_path, rel_start, rel_end)
        for ci, (card_path, ra, rb) in enumerate(sub_cards):
            ca, cb = a + ra, a + rb
            d = cb - ca
            k = add("-loop", "1", "-framerate", str(FPS), "-t", f"{d:.3f}", "-i", str(card_path))
            zoom_in = (shot_i + ci) % 2 == 0
            z0, z1 = (1.0, 1.07) if zoom_in else (1.07, 1.0)
            # slow Ken Burns zoom: scale grows (or shrinks) with time, then crop back to frame size
            scale_expr = (f"scale=w='iw*({z0}+({z1}-{z0})*(t)/{max(d,0.01):.3f})':"
                           f"h='ih*({z0}+({z1}-{z0})*(t)/{max(d,0.01):.3f})':eval=frame,"
                           f"crop={W}:{H}:(iw-{W})/2:(ih-{H})/2")
            f.append(f"[{k}:v]format=rgba,{scale_expr},"
                     f"fade=t=in:st=0:d={FADE}:alpha=1,fade=t=out:st={max(0, d - FADE):.3f}:d={FADE}:alpha=1,"
                     f"setpts=PTS-STARTPTS+{ca:.3f}/TB[cd{k}]")
            overlay(f"cd{k}", ca, cb)

    # hook text forced into the first 2 seconds, on top of shot 1
    hook_png = cards_by_shot["hook"]
    k = add("-loop", "1", "-framerate", str(FPS), "-t", "2.0", "-i", str(hook_png))
    f.append(f"[{k}:v]format=rgba,"
             f"fade=t=in:st=0:d=0.18:alpha=1,fade=t=out:st=1.7:d=0.3:alpha=1,"
             f"scale=w='iw*(0.92+0.08*min(1,t/0.25))':h='ih*(0.92+0.08*min(1,t/0.25))':eval=frame[hook]")
    overlay("hook", 0.0, 2.0)

    # slim top progress bar reflecting overall video progress (vivid on light bg)
    f.append(f"[{last}]drawbox=x=0:y=0:w=iw:h=14:color=0x17162B@0.10:t=fill,"
             f"drawbox=x=0:y=0:w='iw*t/{total:.3f}':h=14:color=0x7C3AED@0.95:t=fill,"
             f"ass='{_esc(ass)}':fontsdir='{_esc(FONTS)}'[vout]")

    vi = add("-i", str(voice))
    if music and Path(music).exists():
        mi = add("-stream_loop", "-1", "-i", str(music))
        f.append(f"[{vi}:a]asplit=2[vo][sc]")
        f.append(f"[{mi}:a]lowpass=f=4200,volume=0.18,afade=t=out:st={max(0, total - 1.5):.3f}:d=1.5[mu]")
        f.append("[mu][sc]sidechaincompress=threshold=0.02:ratio=6:attack=15:release=350[duck]")
        f.append("[vo][duck]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]")
        amap = "[aout]"
    else:
        amap = f"{vi}:a"

    cmd = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(f),
           "-map", "[vout]", "-map", amap, "-t", f"{total:.3f}",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", str(CRF), "-pix_fmt", "yuv420p",
           "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    log.info("rendering %s (%.1fs, %d shots)", out.name, total, len(spans))
    run(cmd)


# ════════════════════════════════════════════════════════════════════
def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    OUT_DIR.mkdir(exist_ok=True)

    log.info("1/4 synthesizing voice-over (mbrola-fr1, offline male French voice)…")
    voice, timeline, total = build_voiceover(WORK)

    log.info("2/4 building French karaoke subtitles with keyword highlights…")
    ass = WORK / "subs.ass"
    build_ass(timeline, ass)

    log.info("3/4 drawing bright/vivid app-window mockup shots…")
    cards_dir = WORK / "cards"
    cards_dir.mkdir()
    shot1_hook(cards_dir / "s1.png")
    shot2_open(cards_dir / "s2.png")
    shot3_sources(cards_dir / "s3.png")
    for i, pct in enumerate((0.35, 1.0)):
        shot4_progress(cards_dir / f"s4_{i}.png", pct)
    shot5_two_voices(cards_dir / "s5_a.png", "Voix A")
    shot5_two_voices(cards_dir / "s5_b.png", "Voix B")
    shot6_questions(cards_dir / "s6.png")
    shot7_anywhere(cards_dir / "s7.png")
    shot8_cta(cards_dir / "s8.png")

    hook_png = cards_dir / "s1.png"  # shot1 image doubles as the forced 0-2s hook overlay

    spans = section_spans(timeline, total)
    d5 = spans[4][1] - spans[4][0]
    cards_by_shot = {
        "hook": hook_png,
        0: [(cards_dir / "s1.png", 0, spans[0][1] - spans[0][0])],
        1: [(cards_dir / "s2.png", 0, spans[1][1] - spans[1][0])],
        2: [(cards_dir / "s3.png", 0, spans[2][1] - spans[2][0])],
        3: [(cards_dir / "s4_0.png", 0, (spans[3][1] - spans[3][0]) * 0.55),
            (cards_dir / "s4_1.png", (spans[3][1] - spans[3][0]) * 0.55, spans[3][1] - spans[3][0])],
        4: [(cards_dir / "s5_a.png", 0, d5 * 0.5), (cards_dir / "s5_b.png", d5 * 0.5, d5)],
        5: [(cards_dir / "s6.png", 0, spans[5][1] - spans[5][0])],
        6: [(cards_dir / "s7.png", 0, spans[6][1] - spans[6][0])],
        7: [(cards_dir / "s8.png", 0, spans[7][1] - spans[7][0])],
    }

    log.info("4/4 rendering final video (gradient bg + zooms + progress bar + subtitles + music)…")
    music_path = gen_music(total, WORK / "music.wav", seed_text="notebooklm-test")
    out = OUT_DIR / "test_notebooklm.mp4"
    assemble(cards_by_shot, timeline, total, voice, ass, music_path, out)

    shutil.rmtree(WORK, ignore_errors=True)
    log.info("DONE -> %s (%.1fs)", out, total)
    print(str(out))


if __name__ == "__main__":
    main()
