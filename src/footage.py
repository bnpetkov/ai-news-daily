"""v3 footage: 4-6 short clips per story, picked from the story's keywords.

Per story: Pixabay clips (PIXABAY_API_KEY) → assets/broll/ clips by tag → procedural animations,
plus a Playwright screenshot of the article. No clip is used twice in one video.
Every clip is cut to a 3.2 s, 720x1280 mp4 segment, so the renderer only ever decodes small files.
"""
import hashlib
import os
import re
import subprocess
import time
from collections import Counter
from pathlib import Path

import requests

from . import broll
from .util import ROOT, log

UA = "ia1minute-test/3.0 (news video generator)"
SEG = 3.2
STOP = set("""the and for with from that this these those have has had will would could been were was are not but about
after before into over under more most than then now just also who which what when where how why because while amid
new says said they their there its his her them such only still even much many some other another every each""".split())
CONCEPTS = [  # regex on the English script → good stock-footage query
    (r"encrypt|cipher|cryptograph|\bcodes?\b", "encryption code"), (r"quantum", "quantum computer"),
    (r"\bchips?\b|gpu|semiconductor|processor", "microchip"), (r"\bgames?\b|steam|gaming|valve", "video game"),
    (r"congress|lawmaker|senate|testif", "capitol building"), (r"robot|humanoid", "robot"),
    (r"data cent|server", "data center"), (r"privacy|security|hack|breach|attack", "cybersecurity"),
    (r"china|chinese", "china city"), (r"\bmodels?\b|llm|chatbot", "computer screen"),
    (r"slop|content|video|image", "video editing"), (r"startup|funding|billion|valuation|\bipo\b|stock", "stock market"),
    (r"phone|smartphone|device|gadget", "smartphone"), (r"court|judge|lawyer|lawsuit", "courtroom"),
    (r"\bcars?\b|driving|autonomous", "self driving car"), (r"health|medical|doctor", "hospital"),
]
GENERIC = ["microchip", "data center", "keyboard typing", "robot", "computer screen", "city night"]


def queries(story: dict, n: int = 8) -> list[str]:
    """Specific first (script's own queries, concepts found in the text), generic tech last."""
    en = " ".join(story.get("sentences_en", []) + [story.get("broll_query_en") or ""]).lower()
    out = (list(story.get("visual_queries_en") or []) + list(story.get("broll_queries_en") or [])
           + ([story["broll_query_en"]] if story.get("broll_query_en") else []))
    out += [q for rx, q in CONCEPTS if re.search(rx, en)]
    words = [w for w in re.findall(r"[a-z]{5,}", en) if w not in STOP]
    out += [w for w, _ in Counter(words).most_common(3)]
    out += GENERIC
    seen, uniq = set(), []
    for q in out:
        if q not in seen:
            seen.add(q)
            uniq.append(q)
    return uniq[:n]


def _local(src: str, folder: Path) -> str | None:
    """URL → cached local file (one download per video, 429-aware); local paths pass through."""
    if not src.startswith("http"):
        return src
    p = folder / ("dl_" + hashlib.sha1(src.encode()).hexdigest()[:10] + ".bin")
    if p.exists():
        return str(p)
    for attempt in range(4):
        try:
            with requests.get(src, stream=True, timeout=60, headers={"User-Agent": UA}) as r:
                if r.status_code == 429:
                    time.sleep(6 * (attempt + 1))
                    continue
                r.raise_for_status()
                if int(r.headers.get("content-length", 0)) > 60_000_000:  # long 4K-ish sources: not worth it
                    return None
                with open(p, "wb") as out:
                    for chunk in r.iter_content(1 << 16):
                        out.write(chunk)
            return str(p)
        except requests.RequestException as e:
            log.warning("download failed (%s): %s", src[-40:], str(e)[:100])
            time.sleep(3)
    return None


def _segment(src: str, start: float, dst: Path) -> bool:
    """Cut SEG seconds out of a file or URL, cover-cropped to 720x1280. ffmpeg only fetches what it needs."""
    src = _local(src, dst.parent)
    if not src:
        return False
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-i", src, "-t", str(SEG), "-an",
           "-vf", "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,fps=30",
           "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-pix_fmt", "yuv420p", str(dst)]
    for attempt in range(3):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        except (subprocess.SubprocessError, OSError) as e:
            err = str(e)
        else:
            if r.returncode == 0 and dst.exists() and dst.stat().st_size > 20_000:
                return True
            err = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else f"exit {r.returncode}"
        time.sleep(3 * (attempt + 1))
    log.warning("segment failed (%s): %s", src[-50:], err[-140:])
    return False


def _download(url: str, dst: Path) -> Path:
    with requests.get(url, stream=True, timeout=60, headers={"User-Agent": UA}) as r:
        r.raise_for_status()
        with open(dst, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
    return dst


def pixabay_candidates(query: str, key: str, work: Path, tag: str, used: set) -> list[dict]:
    r = requests.get("https://pixabay.com/api/videos/", params={"key": key, "q": query, "per_page": 10}, timeout=20)
    r.raise_for_status()
    for h in r.json().get("hits", []):
        url = (h["videos"].get("medium") or h["videos"].get("small") or {}).get("url")
        if url and h.get("duration", 0) >= 4 and f"pixabay:{h['id']}" not in used:
            used.add(f"pixabay:{h['id']}")
            return [{"src": str(_download(url, work / f"{tag}_pb.mp4")), "seek": 0.5, "credit": "Pixabay"}]
    return []


# local library assets/broll/: tagged by folder (server/x.mp4) or file-name prefix (city-night_02.mp4)
TAGS = {
    "server": r"server|data cent|cloud|infrastructure", "code": r"\bcode|coding|software|developer|open.?source|programm",
    "phone": r"phone|smartphone|\bapps?\b|mobile|setting", "chip": r"\bchips?\b|gpu|semiconductor|processor|nvidia",
    "robot": r"robot|humanoid|autonom", "data": r"\bdata|privacy|encrypt|training|search history|model",
    "city-night": r"city|government|regulat|\blaw\b|court", "people-laptop": r"\bwork|job|office|business|users?\b",
}


def clip_tag(rel: Path) -> str | None:
    if len(rel.parts) > 1:
        return rel.parts[0] if rel.parts[0] in TAGS else None
    return next((t for t in sorted(TAGS, key=len, reverse=True) if rel.stem.lower().startswith(t)), None)


def local_candidates(story_en: str, used: set) -> list[dict]:
    """Local clips whose tag matches the story, best match first; never one already used."""
    d = ROOT / "assets" / "broll"
    if not d.is_dir():
        return []
    score = {t: len(re.findall(rx, story_en)) for t, rx in TAGS.items()}
    clips = [(p, clip_tag(p.relative_to(d))) for p in sorted(d.rglob("*")) if p.suffix.lower() in broll.LOCAL_EXT]
    clips = sorted(((p, t) for p, t in clips if t and score[t] and str(p) not in used), key=lambda x: -score[x[1]])
    used.update(str(p) for p, _ in clips[:2])
    return [{"src": str(p), "seek": 0, "credit": ""} for p, _ in clips[:2]]


# procedural animations drawn by render_v3.Anim, picked from the story's words (first match first)
ANIMS = [(r"encrypt|cipher|homomorph|padlock", "lock"), (r"privacy|setting|opt.?out|protect", "toggle"),
         (r"\bcode|software|developer|server|open.?source", "code"), (r".", "chart")]


def anims_for(story_en: str) -> list[str]:
    first = next(a for rx, a in ANIMS if re.search(rx, story_en))
    return [first] + [a for _, a in ANIMS if a != first]


def screenshot(url: str, dst: Path) -> Path | None:
    """Phone-sized screenshot of the article top (Playwright, headless Chromium) or None."""
    pw = Path.home() / ".npm" / "_npx"
    core = next(iter(sorted(pw.glob("*/node_modules/playwright-core"))), None)
    chrome = next(iter(sorted((Path.home() / ".cache" / "ms-playwright").glob(
        "chromium_headless_shell-*/*/chrome-headless-shell"), reverse=True)), None)
    if not (url and core and chrome):
        return None
    r = subprocess.run(["node", str(ROOT / "tools" / "screenshot.cjs"), url, str(dst)], capture_output=True, text=True,
                       timeout=90, env={**os.environ, "PW_CORE": str(core), "PW_CHROME": str(chrome)})
    if r.returncode or not dst.exists():
        log.warning("screenshot %s failed: %s", url, r.stderr.strip()[:150])
        return None
    return dst


def fetch_story(story: dict, work: Path, tag: str, used: set, want: int = 2) -> tuple[list[dict], set]:
    """→ ([{path, kind: clip|screenshot|anim, ...}], sources used). Order = shot order inside the story:
    clip, article screenshot, animation, clip, … ; Pixabay first, then assets/broll/ by tag, then animations."""
    pb = os.environ.get("PIXABAY_API_KEY")
    en = " ".join(story.get("sentences_en", []) + [story.get("broll_query_en") or "", story.get("headline_fr", "")]).lower()
    cands, sources = [], set()
    for qi, q in enumerate(queries(story) if pb else []):
        if len(cands) >= want:
            break
        try:
            got = pixabay_candidates(q, pb, work, f"{tag}{qi}", used)
        except Exception as e:
            log.warning("pixabay '%s' failed: %s", q, type(e).__name__)  # never the URL: it carries the key
            continue
        if got:
            log.info("footage '%s' → pixabay", q)
            cands += got
            sources.add("pixabay")
    if len(cands) < want:
        got = local_candidates(en, used)[:want - len(cands)]
        cands += got
        sources |= {"local"} if got else set()
    done = [(c, _segment(c["src"], c["seek"], work / f"{tag}_{i}.mp4")) for i, c in enumerate(cands)]  # one at a time
    clips = [{"path": work / f"{tag}_{i}.mp4", "kind": "clip", "credit": c["credit"]} for i, (c, ok) in enumerate(done) if ok]
    anims = [{"path": None, "kind": "anim", "anim": a, "credit": ""} for a in anims_for(en)]
    shot = screenshot(story.get("url", ""), work / f"{tag}_page.png") if story.get("url") else None
    # 3rd shot: the first two sit under the story title card
    rest = clips[:1] + anims[:1] + clips[1:] + anims[1:]
    items = rest[:2] + ([{"path": shot, "kind": "screenshot", "source": story.get("source", ""), "credit": ""}]
                        if shot else []) + rest[2:]
    sources |= {"screenshot"} if shot else set()
    sources |= {"procedural"}
    log.info("%s: %d clips, screenshot %s, anims %s", tag, len(clips), bool(shot), [a["anim"] for a in anims])
    return items, sources
