"""B-roll: fast-cut footage behind the hook and every story.

For each section 2–3 different clips are collected, then ONE ready-made clip is assembled per section:
a new shot every ~2.6 s, slow punch-in / punch-out on alternate shots, a short white flash on every cut
and one common colour grade. render.py just lays that clip behind the cards.

Sources, in this order:
  1. Pexels (free key in .env as PEXELS_API_KEY, https://www.pexels.com/api/) — queries come from the
     script (broll_queries_en per story, hook_broll_query_en for the hook)
  1b. Pixabay (free key in .env as PIXABAY_API_KEY, https://pixabay.com/api/docs/) — used when there is
     no Pexels key (Pexels has paused new keys)
  2. your own clips: every *.mp4 / *.mov in assets/broll/ (e.g. Kling clips, or your own footage)
Without either, the animated gradient background is used.

config.yaml (optional):  broll: {enabled: true, shot_seconds: 2.6, local_dir: assets/broll}
"""
import os
import random
import zlib
from pathlib import Path

import requests

from .util import ROOT, duration, log, run

API = "https://api.pexels.com/videos/search"
LOCAL_EXT = {".mp4", ".mov", ".m4v", ".webm"}


def _pick_file(video: dict) -> dict | None:
    """Portrait HD file closest to 1920 px high; failing that a landscape HD one (cropped to portrait)."""
    mp4 = [f for f in video.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("width") and f.get("height")]
    portrait = [f for f in mp4 if f["height"] > f["width"] and 1000 <= f["height"] <= 2000]
    if portrait:
        return min(portrait, key=lambda f: abs(f["height"] - 1920))
    land = [f for f in mp4 if f["width"] >= f["height"] and 720 <= f["height"] <= 1440]
    return min(land, key=lambda f: abs(f["height"] - 1080)) if land else None


def _search(query: str, key: str, portrait: bool) -> list[dict]:
    params = {"query": query, "per_page": 15, "size": "medium"}
    if portrait:
        params["orientation"] = "portrait"
    r = requests.get(API, headers={"Authorization": key}, timeout=20, params=params)
    r.raise_for_status()
    return r.json().get("videos", [])


def _fetch_pexels(query: str, dst: Path, used_ids: set, min_seconds: float = 4.0) -> Path | None:
    """One Pexels clip for `query` (never the same video twice in an episode)."""
    key = os.environ.get("PEXELS_API_KEY")
    if not key or not query:
        return None
    try:
        for portrait in (True, False):
            videos = [v for v in _search(query, key, portrait) if v["id"] not in used_ids and v.get("duration", 0) >= 3]
            # clips long enough to give a fresh shot, ideally around 8–15 s
            videos.sort(key=lambda v: (v.get("duration", 0) < min_seconds, abs(v.get("duration", 0) - 10)))
            for v in videos:
                f = _pick_file(v)
                if not f:
                    continue
                with requests.get(f["link"], stream=True, timeout=60) as resp:
                    resp.raise_for_status()
                    with open(dst, "wb") as out:
                        for chunk in resp.iter_content(1 << 16):
                            out.write(chunk)
                used_ids.add(v["id"])
                log.info("b-roll '%s' → pexels #%s (%ss, %s)", query, v["id"], v.get("duration"),
                         "portrait" if portrait else "landscape")
                return dst
    except Exception as e:
        log.warning("b-roll '%s' failed: %s", query, e)
    return None


PIXABAY_API = "https://pixabay.com/api/videos/"


def _fetch_pixabay(query: str, dst: Path, used_ids: set, min_seconds: float = 4.0) -> Path | None:
    """One Pixabay clip for `query` (landscape mostly; render.py crops it to portrait)."""
    key = os.environ.get("PIXABAY_API_KEY")
    if not key or not query:
        return None
    try:
        r = requests.get(PIXABAY_API, timeout=20,
                         params={"key": key, "q": query[:100], "video_type": "film", "per_page": 20, "safesearch": "true"})
        r.raise_for_status()
        hits = [h for h in r.json().get("hits", []) if ("px", h["id"]) not in used_ids and h.get("duration", 0) >= 3]
        hits.sort(key=lambda h: (h.get("duration", 0) < min_seconds, abs(h.get("duration", 0) - 10)))
        for h in hits:
            vids = h.get("videos", {})
            f = next((vids[k] for k in ("large", "medium", "small") if vids.get(k, {}).get("url")
                      and vids[k].get("height", 0) >= 720), None)
            if not f:
                continue
            with requests.get(f["url"], stream=True, timeout=60) as resp:
                resp.raise_for_status()
                with open(dst, "wb") as out:
                    for chunk in resp.iter_content(1 << 16):
                        out.write(chunk)
            used_ids.add(("px", h["id"]))
            log.info("b-roll '%s' → pixabay #%s (%ss)", query, h["id"], h.get("duration"))
            return dst
    except Exception as e:
        log.warning("b-roll '%s' (pixabay) failed: %s", query, e)
    return None


def fetch_clip(query: str, dst: Path, used_ids: set, min_seconds: float = 4.0) -> Path | None:
    """Pexels first, then Pixabay."""
    return (_fetch_pexels(query, dst, used_ids, min_seconds)
            or _fetch_pixabay(query, dst, used_ids, min_seconds))


def has_stock_key() -> bool:
    return bool(os.environ.get("PEXELS_API_KEY") or os.environ.get("PIXABAY_API_KEY"))


def local_clips(cfg: dict) -> list[Path]:
    d = Path((cfg.get("broll") or {}).get("local_dir") or "assets/broll")
    d = d if d.is_absolute() else ROOT / d
    return sorted(p for p in d.glob("*") if p.suffix.lower() in LOCAL_EXT) if d.is_dir() else []


def compose(cfg: dict, clips: list[Path], dur: float, dst: Path, seed: str) -> Path | None:
    """Assemble `clips` into one 9:16 clip of exactly `dur` seconds: fast cuts, punch zoom, flash, grade."""
    v = cfg["video"]
    W, H, fps = v["width"], v["height"], v["fps"]
    shot = float((cfg.get("broll") or {}).get("shot_seconds", 2.6))
    n = max(1, round(dur / shot))
    sd = dur / n
    rnd = random.Random(zlib.crc32(seed.encode()))
    inputs, chains = [], []
    for i in range(n):
        clip = clips[i % len(clips)]
        cd = duration(clip)
        reuse = i // len(clips)                         # same clip again → another part of it
        room = cd - sd - 0.1
        off = 0.0 if room <= 0 else room * ((reuse * 0.45 + rnd.random() * 0.35) % 1.0)
        if room <= 0:
            inputs += ["-stream_loop", "-1"]
        inputs += ["-ss", f"{off:.2f}", "-t", f"{sd + 0.1:.3f}", "-i", str(clip)]
        z = f"(1+0.13*t/{sd:.3f})" if i % 2 == 0 else f"(1.13-0.13*t/{sd:.3f})"   # punch in / out
        c = (f"[{i}:v]fps={fps},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
             f"scale=w='trunc({W}*{z}/2)*2':h='trunc({H}*{z}/2)*2':eval=frame,crop={W}:{H},"
             f"eq=contrast=1.07:saturation=0.9:brightness=-0.02,setsar=1")
        if i > 0:
            c += ",fade=t=in:st=0:d=0.12:color=white"       # flash on every cut
        chains.append(c + f",trim=duration={sd:.3f},setpts=PTS-STARTPTS[s{i}]")
    graph = ";".join(chains) + ";" + "".join(f"[s{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0,format=yuv420p[o]"
    try:
        run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph, "-map", "[o]", "-t", f"{dur:.3f}",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-r", str(fps), "-an", str(dst)])
    except Exception as e:
        log.warning("b-roll compose failed (%s) → plain background for this section", str(e)[:300])
        return None
    log.info("b-roll %s: %d shots × %.1fs from %d clips", dst.name, n, sd, len(clips))
    return dst


def _queries(script: dict, name: str) -> list[str]:
    if name == "hook":
        q = [script.get("hook_broll_query_en")]
        if not q[0] and script.get("stories"):                       # fall back to the first story's topic
            q = [(script["stories"][0].get("broll_queries_en") or [script["stories"][0].get("broll_query_en")])[-1]]
        return [x for x in q if x]
    i = int(name.removeprefix("story")) - 1
    s = script["stories"][i]
    q = s.get("broll_queries_en") or [s.get("broll_query_en")]
    return [x for x in q if x][:3]


def fetch_all(cfg: dict, script: dict, spans: list, workdir: Path) -> dict[str, Path]:
    """{section: ready-made clip} for the hook and every story (the outro stays clean)."""
    if not (cfg.get("broll") or {}).get("enabled", True):
        return {}
    have_key = has_stock_key()
    local = local_clips(cfg)
    if not have_key and not local:
        log.info("no PEXELS/PIXABAY key and no clips in assets/broll → animated background only")
        return {}
    out, used = {}, set()
    for name, a, b in spans:
        if name != "hook" and not name.startswith("story"):
            continue
        clips: list[Path] = []
        if have_key:
            qs = _queries(script, name)
            want = 2 if name == "hook" else 3
            for j in range(want):                       # one clip per query, then more of the first query
                q = qs[j] if j < len(qs) else (qs[0] if qs else "")
                p = fetch_clip(q, workdir / f"raw_{name}_{j}.mp4", used)
                if p:
                    clips.append(p)
        if not clips and local:                          # own clips: a different pick for each section
            rnd = random.Random(zlib.crc32(name.encode()) ^ zlib.crc32(script.get("date", "").encode()))
            clips = rnd.sample(local, min(3, len(local)))
        if not clips:
            continue
        p = compose(cfg, clips, b - a, workdir / f"broll_{name}.mp4", seed=f"{script.get('date', '')}{name}")
        if p:
            out[name] = p
    return out
