"""v2 renderer: a new shot every 2–4 s. Frames are drawn with PIL and piped to ffmpeg, which burns the
word-by-word subtitles and ducks the music under the voice."""
import math
import os
import re
import subprocess
import wave
from pathlib import Path

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageOps

from . import avatar, broll
from .render import _esc, section_spans
from .util import ROOT, log
from .visuals import _fit, _fmt, _font, _parse_number, _rgb

UA = {"User-Agent": "ia1minute/2.0 (news video generator)"}
COMMONS = "https://commons.wikimedia.org/w/api.php"


# ── assets ───────────────────────────────────────────────────
def commons_image(query: str, dst: Path, used: set) -> str | None:
    """Downloads a freely licensed photo; returns its credit line. Retries with a shorter query."""
    words = query.split()
    while words:
        try:
            r = requests.get(COMMONS, headers=UA, timeout=20, params={
                "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": 15,
                "gsrsearch": f"{' '.join(words)} filetype:bitmap", "prop": "imageinfo",
                "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1920})
            r.raise_for_status()
            for p in sorted(r.json().get("query", {}).get("pages", {}).values(), key=lambda p: p["index"]):
                i = p["imageinfo"][0]
                meta = i.get("extmetadata", {})
                lic = meta.get("LicenseShortName", {}).get("value", "")
                if p["title"] in used or i["mime"] != "image/jpeg" or i["width"] < 1200 \
                        or not re.match(r"(CC|Public domain)", lic):
                    continue
                d = requests.get(i["thumburl"], headers=UA, timeout=30)
                d.raise_for_status()
                dst.write_bytes(d.content)
                used.add(p["title"])
                artist = re.sub(r"<[^>]+>", "", meta.get("Artist", {}).get("value", "")).strip()[:60]
                log.info("image '%s' → %s", query, p["title"])
                return f"{artist or 'Wikimedia Commons'} ({lic}) {i['descriptionurl']}"
        except Exception as e:
            log.warning("image '%s' failed: %s", query, e)
        words = words[:-1]
    return None


def fetch_media(script: dict, work: Path) -> tuple[dict, list[str]]:
    """{section: [paths]} — Pexels clips first (needs PEXELS_API_KEY), then Commons photos."""
    media, credits, used, used_clips = {}, [], set(), set()
    for i, s in enumerate(script["stories"], 1):
        got = media[f"story{i}"] = []
        for j, q in enumerate((s.get("visual_queries_en") or [s.get("broll_query_en", "technology")])[:3]):
            clip = broll.fetch_clip(q, 4, work / f"clip{i}_{j}.mp4", used_clips)
            if clip:
                got.append(clip)
                continue
            img = work / f"img{i}_{j}.jpg"
            credit = commons_image(q, img, used)
            if credit:
                got.append(img)
                credits.append(credit)
    if os.environ.get("PEXELS_API_KEY"):
        script["_broll_used"] = True
    return media, credits


# ── shots ────────────────────────────────────────────────────
def split(a: float, b: float, longest: float) -> list[tuple[float, float]]:
    n = max(1, math.ceil((b - a) / longest - 1e-9))
    return [(a + (b - a) * k / n, a + (b - a) * (k + 1) / n) for k in range(n)]


def plan(script: dict, spans: list, media: dict, longest: float) -> list[dict]:
    shots, everything = [], [p for v in media.values() for p in v]
    for name, a, b in spans:
        story = script["stories"][int(name[5:]) - 1] if name.startswith("story") else None
        for k, (s, e) in enumerate(split(a, b, longest)):
            pool = (media.get(name) if story else everything) or [None]
            if name == "hook":
                kind = "big" if k == 0 else "image"
            elif name == "outro":
                kind = "outro"
            else:
                has_fig = bool((story.get("key_figure") or {}).get("value"))
                cycle = ["title", "figure" if has_fig else "phrase", "image",
                         "avatar" if name == "story2" else "phrase", "image"]
                kind = cycle[k % len(cycle)]
            shots.append({"kind": kind, "start": s, "end": e, "section": name, "new": k == 0, "story": story,
                          "media": pool[k % len(pool)], "n": len(shots)})
    return shots


# ── drawing ──────────────────────────────────────────────────
def text_block(text: str, size: int, color: str, W: int, max_lines=3, weight="Black", box=None) -> Image.Image:
    d = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    f, lines = _fit(d, text, weight, W - 160, max_lines, size, 44)
    lh = int(sum(f.getmetrics()) * 1.02)
    img = Image.new("RGBA", (W, lh * len(lines) + 40), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        w = d.textlength(line, font=f)
        x, y = (W - w) / 2, 20 + i * lh
        if box:
            d.rounded_rectangle((x - 28, y - 4, x + w + 28, y + lh - 6), radius=24, fill=box)
        d.text((x, y), line, font=f, fill=_rgb(color), stroke_width=0 if box else 5, stroke_fill=(0, 0, 0, 220))
    return img


def fallback_bg(cfg, W: int, H: int, n: int) -> Image.Image:
    cols = cfg["video"]["colors"]["bg"]
    a, b = (np.array(_rgb(cols[(n + k) % len(cols)])[:3], float) for k in (0, 1))
    k = np.linspace(0, 1, H)[:, None, None]
    return Image.fromarray(np.broadcast_to(a + (b - a) * k, (H, W, 3)).astype(np.uint8))


class Background:
    """Photo with zoom + pan, video clip, or gradient."""
    def __init__(self, cfg, shot, W, H, fps, dim):
        self.W, self.H, self.n, self.proc, self.img = W, H, shot["n"], None, None
        self.frames = int((shot["end"] - shot["start"]) * fps) + 2
        m = shot["media"]
        if m and m.suffix == ".mp4":
            self.dim = dim
            self.proc = subprocess.Popen(
                ["ffmpeg", "-v", "error", "-stream_loop", "-1", "-i", str(m), "-vf",
                 f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={fps}",
                 "-frames:v", str(self.frames), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
            return
        if m:
            img = ImageOps.exif_transpose(Image.open(m)).convert("RGB")
            s = max(W * 1.15 / img.width, H * 1.15 / img.height)
            img = img.resize((int(img.width * s) + 1, int(img.height * s) + 1), Image.LANCZOS)
        else:
            img = fallback_bg(cfg, int(W * 1.15), int(H * 1.15), shot["n"])
        self.img = ImageEnhance.Brightness(img).enhance(dim)

    def frame(self, p: float, punch: float) -> Image.Image:
        if self.proc:
            raw = self.proc.stdout.read(self.W * self.H * 3)
            if len(raw) == self.W * self.H * 3:
                self.last = ImageEnhance.Brightness(Image.frombytes("RGB", (self.W, self.H), raw)).enhance(self.dim)
            img = self.last
            w, h = self.W / punch, self.H / punch
            x, y = (self.W - w) / 2, (self.H - h) / 2
        else:
            img = self.img
            z = (1.0 + 0.12 * (p if self.n % 2 else 1 - p)) * punch  # alternate zoom in / out
            w, h = self.W * 1.15 / z, self.H * 1.15 / z
            q = p if self.n % 4 < 2 else 1 - p                      # alternate pan direction
            x, y = (img.width - w) * (0.2 + 0.6 * q), (img.height - h) / 2
        return img.resize((self.W, self.H), Image.BILINEAR, box=(x, y, x + w, y + h))

    def close(self):
        if self.proc:
            self.proc.kill()
            self.proc.wait()


def layers_for(cfg, script, shot, W) -> list[tuple[Image.Image, int]]:
    c = cfg["video"]["colors"]
    s, kind = shot["story"], shot["kind"]
    accent_box = _rgb(c["accent"], 235)
    brand = (text_block(cfg["video"]["brand"], 44, c["text"], W, 1, "Bold", box=accent_box), 90)
    if kind == "big":
        big = text_block(script["hook_big"], 330, c["accent2"], W, 2)
        return [(big, 420),
                (text_block(script.get("hook_big_label", ""), 90, c["text"], W, 3, "ExtraBold"), 440 + big.height)]
    if not s:
        if kind == "outro":
            return [brand, (text_block("Abonne-toi !", 150, c["text"], W, 1), 300),
                    (text_block(cfg["video"]["handle"], 70, c["text"], W, 1, box=accent_box), 520)]
        return [brand, (text_block(script.get("hook_big_label", ""), 110, c["text"], W), 420)]
    punch = s.get("punch_fr") or s["headline_fr"]
    if kind == "title":
        return [brand, (text_block(f"{shot['section'][5:]}/{len(script['stories'])}", 130, c["accent2"], W, 1), 250),
                (text_block(s["headline_fr"], 128, c["text"], W), 480),
                (text_block(f"Source : {s['source']}", 44, c["muted"], W, 1, "SemiBold"), 1000)]
    if kind == "figure":
        return [brand, (text_block(s["key_figure"].get("label", ""), 80, c["text"], W, 3, "ExtraBold"), 940)]
    if kind == "phrase":
        return [brand, (text_block(punch.upper(), 150, c["text"], W, 3, box=accent_box), 560)]
    if kind == "avatar":
        return [brand, (text_block(punch, 96, c["accent2"], W, 2), 270)]
    return [brand, (text_block(punch, 72, c["text"], W, 2, "ExtraBold", box=(8, 10, 30, 200)), 250)]


def counting(value: str, e: float) -> str:
    parsed = _parse_number(value)
    if not parsed:
        return value
    pre, num, decs, sep, post, signed = parsed
    if decs == 0 and 1900 <= num <= 2100:  # a year does not count up
        return value
    return f"{pre}{_fmt(num * e, decs, sep, signed)}{post}".strip()


def voice_levels(voice: Path, fps: int) -> np.ndarray:
    with wave.open(str(voice)) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(float)
        step = w.getframerate() * w.getnchannels() // fps
    rms = np.array([np.sqrt(np.mean(pcm[i:i + step] ** 2)) for i in range(0, len(pcm), step)])
    return np.clip(rms / (np.percentile(rms, 95) + 1e-9), 0, 1)


def render(cfg, script, timeline, total: float, voice: Path, ass: Path, music: Path, media: dict,
           work: Path, out: Path):
    v = cfg["video"]
    W, H, fps, c = v["width"], v["height"], v["fps"], v["colors"]
    shots = plan(script, section_spans(timeline, total), media, cfg["v2"]["shot_max"])
    face = None
    src = ROOT / cfg["avatar"]["file"]
    if src.exists():
        avatar._cutout(src, 620, c["accent"], work / "face.png")
        face = Image.open(work / "face.png").convert("RGBA")
    levels = voice_levels(voice, fps)
    cmd = ["ffmpeg", "-y", "-v", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
           "-i", str(voice), "-stream_loop", "-1", "-i", str(music), "-filter_complex",
           f"[0:v]ass='{_esc(ass)}':fontsdir='{_esc(ROOT / 'assets' / 'fonts')}'[v];"
           "[1:a]aformat=channel_layouts=stereo,asplit[vo][key];"
           f"[2:a]aformat=channel_layouts=stereo,loudnorm=I={v['music_lufs']}:TP=-6,aresample=48000[mu];"
           "[mu][key]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=350[duck];"
           "[vo][duck]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a]",
           "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}", "-c:v", "libx264", "-preset", "veryfast",
           "-crf", str(v["crf"]), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
           "-movflags", "+faststart", str(out)]
    log.info("rendering %d shots, %.1fs", len(shots), total)
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    n_total, i, bg, layers = int(total * fps), -1, None, []
    for n in range(n_total):
        t = n / fps
        while i + 1 < len(shots) and t >= shots[i + 1]["start"] - 1e-9:
            i += 1
            if bg:
                bg.close()
            sh = shots[i]
            dim = {"image": 0.8, "title": 0.5, "outro": 0.35}.get(sh["kind"], 0.4)
            bg, layers = Background(cfg, sh, W, H, fps, dim), layers_for(cfg, script, sh, W)
        sh = shots[i]
        local, d = t - sh["start"], sh["end"] - sh["start"]
        enter = min(1.0, local / 0.22)
        ease = 1 - (1 - enter) ** 3
        # punch zoom on every cut (not on the very first frame: the hook must read at once)
        img = bg.frame(min(1.0, local / d), 1 + (0.14 * (1 - ease) if i else 0))
        if sh["kind"] in ("avatar", "outro") and face:
            lvl = float(levels[min(n, len(levels) - 1)])
            cx, cy = W // 2, 1000 if sh["kind"] == "outro" else 900
            size = int(620 * (0.85 + 0.15 * ease))
            r = size // 2 + 14 + int(30 * lvl)
            ImageDraw.Draw(img).ellipse((cx - r, cy - r, cx + r, cy + r), outline=_rgb(c["accent2"])[:3], width=14)
            f_img = face.resize((size, size), Image.BILINEAR)
            img.paste(f_img, (cx - size // 2, cy - size // 2), f_img)
        for k, (layer, y) in enumerate(layers):
            dx = 0
            if i and k:  # text slides in from alternating sides; the brand pill stays put
                dx = int((1 - ease) * W * (1 if i % 2 else -1))
            if sh["kind"] == "big":  # hook: slam in, readable from frame 0
                s = 1 + 0.25 * max(0.0, 1 - local / 0.3)
                if s > 1:
                    big = layer.resize((int(layer.width * s), int(layer.height * s)), Image.BILINEAR)
                    img.paste(big, ((W - big.width) // 2, y - (big.height - layer.height) // 2), big)
                    continue
            img.paste(layer, (dx, y), layer)
        if sh["kind"] == "figure":
            p = min(1.0, local / min(1.2, d * 0.6))
            num = text_block(counting(str(sh["story"]["key_figure"]["value"]), 1 - (1 - p) ** 3), 280,
                             c["accent2"], W, 1)
            img.paste(num, (0, 520), num)
            draw = ImageDraw.Draw(img)
            draw.rounded_rectangle((140, 905, 140 + max(20, int(800 * p)), 925), radius=10,
                                   fill=_rgb(c["accent"])[:3])
        draw = ImageDraw.Draw(img)
        draw.rectangle((0, 0, W, 18), fill=(70, 70, 90))
        draw.rectangle((0, 0, int(W * (n + 1) / n_total), 18), fill=_rgb(c["accent2"])[:3])
        if sh["new"] and i and local < 0.1:  # flash between stories
            img = Image.blend(img, Image.new("RGB", img.size, (255, 255, 255)), 0.7 * (1 - local / 0.1))
        enc.stdin.write(img.tobytes())
    if bg:
        bg.close()
    enc.stdin.close()
    if enc.wait():
        raise RuntimeError(f"ffmpeg failed ({enc.returncode})")
    return shots
