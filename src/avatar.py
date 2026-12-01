"""Optional avatar presenter (no lip-sync).

  · circular cut-out with a thin outline in the accent colour
  · glowing ring (accent2) that pulses with the loudness of the voice (RMS of voice.wav per video frame)
  · slow "breathing" zoom (±2 %)
  · hook: bigger, centred under the title; then it glides to the bottom-centre for the stories + outro
  · subtitles are moved just ABOVE the avatar (and the story cards are a little more compact),
    so nothing overlaps

config:  avatar: {enabled, file (png/jpg or a looping mp4), size (px, circle diameter), position}
"""
import math
import os
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .util import ROOT, log

VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
LEVELS = 24                    # pre-rendered ring intensities
HOOK_SCALE = 1.15              # avatar size on the hook card
BREATH, BREATH_PERIOD = 0.025, 6.0
MOVE = 0.6                     # seconds to glide from the hook position to the story position
SUB_LINE_H = 80                # approx. height of one subtitle line (size 62 + outline)


def setup(cfg: dict) -> dict | None:
    """Reads the avatar config once → cfg["_avatar"] (geometry) or None when off / file missing."""
    cfg["_avatar"] = None
    a = cfg.get("avatar") or {}
    if not a.get("enabled"):
        return None
    f = Path(a.get("file") or "assets/avatar.png")
    f = f if f.is_absolute() else ROOT / f
    if not f.exists():
        log.warning("avatar enabled but %s not found → video without avatar", f)
        return None
    pos = a.get("position", "bottom-center")
    if pos != "bottom-center":
        raise ValueError(f"avatar.position: only 'bottom-center' is supported, got {pos!r}")
    v = cfg["video"]
    W, H = v["width"], v["height"]
    S = int(a.get("size", 420)) // 2 * 2
    R = max(16, int(S * 0.08)) // 2 * 2        # room around the circle for the glow ring
    P = S + 2 * R                              # canvas (circle + ring)
    cy = H - 24 - P / 2                        # canvas touches the bottom with a 24 px margin
    circle_top = cy - S / 2
    sub_margin = int(H - (circle_top - R / 2))  # subtitle baseline sits just above the ring
    hook_margin = int(cfg["subtitles"]["margin_v"])
    hook_sub_top = H - hook_margin - 2 * SUB_LINE_H
    hook_cy = hook_sub_top - 10 - P * HOOK_SCALE / 2
    mode = a.get("mode", "always")
    if mode not in ("always", "pop"):
        raise ValueError(f"avatar.mode: 'always' or 'pop', got {mode!r}")
    cfg["_avatar"] = {"mode": mode, "story_seconds": float(a.get("story_seconds", 3.0)),
                      "file": f, "is_video": f.suffix.lower() in VIDEO_EXT, "S": S, "R": R, "P": P,
                      "cx": W / 2, "cy": cy, "hook_cy": hook_cy, "sub_margin_v": sub_margin,
                      "hook_sub_margin_v": hook_margin, "sub_top": H - sub_margin - 2 * SUB_LINE_H}
    log.info("avatar %s (%d px) — subtitles moved up to margin_v=%d", f.name, S, sub_margin)
    return cfg["_avatar"]


POP = 0.28                     # pop mode: seconds to grow in / shrink out


def windows(av: dict, spans: list[tuple[str, float, float]], total: float) -> list[tuple[float, float]]:
    """When the avatar is on screen. always → the whole video ; pop → hook, the first
    story_seconds of each story, the outro (it shrinks out at the hook end and pops back in at the
    bottom, so the jump between the two positions is never seen)."""
    if av["mode"] == "always" or not spans:
        return [(0.0, total)]
    out = []
    for name, a, b in spans:
        if name.startswith("story"):
            b = min(b, a + av["story_seconds"])
        if b - a > 2 * POP:
            out.append((a, b))
    return out


def envelope_expr(wins: list[tuple[float, float]]) -> str:
    """ffmpeg expression (of t): 0 when hidden → 1 when shown, smoothstep ramps of POP seconds."""
    parts = [f"clip((t-{a:.3f})/{POP},0,1)*clip(({b:.3f}-t)/{POP},0,1)" if a > 0 else
             f"clip(({b:.3f}-t)/{POP},0,1)*clip(t/0.15,0,1)" for a, b in wins]
    e = parts[0]
    for p in parts[1:]:
        e = f"max({e},{p})"
    return f"(({e})*({e})*(3-2*({e})))"


def _rgb(hex_color: str, alpha: int = 255) -> tuple:
    h = hex_color.lstrip("#").removeprefix("0x")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha


def _circle_mask(S: int, scale: int = 4) -> Image.Image:
    big = Image.new("L", (S * scale, S * scale), 0)
    ImageDraw.Draw(big).ellipse((0, 0, S * scale - 1, S * scale - 1), fill=255)
    return big.resize((S, S), Image.LANCZOS)  # anti-aliased edge


def _border(S: int, color: str, width: int = 5, scale: int = 4) -> Image.Image:
    big = Image.new("RGBA", (S * scale, S * scale), (0, 0, 0, 0))
    ImageDraw.Draw(big).ellipse((0, 0, S * scale - 1, S * scale - 1), outline=_rgb(color), width=width * scale)
    return big.resize((S, S), Image.LANCZOS)


def _cutout(src: Path, S: int, color: str, out: Path, crop: list | None = None):
    """Still image → square (avatar.crop [left, top, side], else centred) → circle with a thin accent outline."""
    im = Image.open(src).convert("RGBA")
    if crop:
        left, top, side = (int(x) for x in crop)
        side = min(side, im.width - left, im.height - top)
    else:
        side = min(im.size)
        left, top = (im.width - side) // 2, (im.height - side) // 2
    im = im.crop((left, top, left + side, top + side)).resize((S, S), Image.LANCZOS)
    im.putalpha(_circle_mask(S))
    im.alpha_composite(_border(S, color))
    im.save(out)


def voice_levels(voice: Path, fps: int, n_frames: int) -> np.ndarray:
    """0..1 loudness per video frame: RMS in dB (−45 dB → 0, −15 dB → 1), fast attack / slow release."""
    with wave.open(str(voice)) as w:
        sr, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        data = w.readframes(w.getnframes())
    if sw != 2:
        raise ValueError(f"{voice}: expected 16-bit PCM")
    x = np.frombuffer(data, np.int16).astype(np.float32) / 32768.0
    x = x.reshape(-1, ch).mean(axis=1)
    hop = sr / fps
    db = np.full(n_frames, -120.0, np.float32)
    for i in range(n_frames):
        seg = x[int(i * hop): int((i + 1) * hop)]
        if len(seg):
            db[i] = 20 * math.log10(float(np.sqrt(np.mean(seg ** 2))) + 1e-9)
    # adaptive scale: −38 dB (pause) → 0, loudest 3 % of speech → 1 ; the curve (^1.6) keeps
    # the ring moving with the syllables instead of sitting at full brightness during speech
    speech = db[db > -60]
    lo, hi = -38.0, (float(np.percentile(speech, 97)) if len(speech) else -12.0)
    lvl = np.clip((db - lo) / max(6.0, hi - lo), 0, 1) ** 1.6
    out, env = np.zeros(n_frames, np.float32), 0.0
    for i in range(n_frames):
        env += (lvl[i] - env) * (0.65 if lvl[i] > env else 0.25)  # fast attack, quicker release
        out[i] = env
    return out


def _ring(P: int, S: int, R: int, x: float, color: str) -> Image.Image:
    """Glowing ring for loudness x (0..1): bigger + brighter when louder."""
    img = Image.new("RGBA", (P, P), (0, 0, 0, 0))
    c = P / 2
    r = S / 2 + 2 + x * R * 0.45
    glow = Image.new("RGBA", (P, P), (0, 0, 0, 0))
    gw = 8 + x * 12
    ImageDraw.Draw(glow).ellipse((c - r, c - r, c + r, c + r), outline=_rgb(color, int(70 + 170 * x)),
                                 width=int(gw))
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(6 + x * 8)))
    ImageDraw.Draw(img).ellipse((c - r, c - r, c + r, c + r), outline=_rgb(color, int(90 + 150 * x)), width=3)
    return img


def build(cfg: dict, voice: Path, total: float, workdir: Path) -> dict:
    """Prepares the files render.py needs: ring frame sequence (+ cut-out / mask / border)."""
    av, v = cfg["_avatar"], cfg["video"]
    S, R, P, fps = av["S"], av["R"], av["P"], v["fps"]
    d = workdir / "avatar"
    d.mkdir(parents=True, exist_ok=True)
    for i in range(LEVELS):
        _ring(P, S, R, i / (LEVELS - 1), v["colors"]["accent2"]).save(d / f"lvl_{i:02d}.png")
    n = int(math.ceil(total * fps)) + 2
    levels = np.rint(voice_levels(voice, fps, n) * (LEVELS - 1)).astype(int)
    frames = d / "ring"
    frames.mkdir(exist_ok=True)
    for i, lv in enumerate(levels):  # one symlink per video frame → cheap image sequence
        link = frames / f"f_{i:05d}.png"
        if link.is_symlink() or link.exists():
            link.unlink()
        os.symlink(f"../lvl_{lv:02d}.png", link)
    out = {"ring": frames / "f_%05d.png"}
    if av["is_video"]:
        _circle_mask(S).save(d / "mask.png")
        _border(S, v["colors"]["accent"]).save(d / "border.png")
        out.update(mask=d / "mask.png", border=d / "border.png")
    else:
        _cutout(av["file"], S, v["colors"]["accent"], d / "cutout.png", (cfg.get("avatar") or {}).get("crop"))
        out["cutout"] = d / "cutout.png"
    return out
