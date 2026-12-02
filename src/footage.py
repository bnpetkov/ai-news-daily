"""v3 footage: 4-6 short clips per story, picked from the story's keywords.

Sources, first that answers wins for each query:
  Pexels (PEXELS_API_KEY) → Pixabay (PIXABAY_API_KEY) → assets/broll/*.mp4 → Wikimedia Commons videos (no key)
  → Wikimedia Commons photos (no key; the renderer gives them a Ken Burns move)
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
COMMONS = "https://commons.wikimedia.org/w/api.php"
LICENSE_OK = re.compile(r"^(CC|Public domain|Copyrighted free use|GPL)", re.I)
SKIP_TITLE = re.compile(r"trailer|teaser|announcement|intro|logo", re.I)  # titles/logos burnt into the picture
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
    out = list(story.get("visual_queries_en") or []) + ([story["broll_query_en"]] if story.get("broll_query_en") else [])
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
    for attempt in range(3):  # Wikimedia rate-limits bursts (HTTP 429): back off and retry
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


def _commons_get(params: dict) -> dict:
    for attempt in range(3):
        r = requests.get(COMMONS, headers={"User-Agent": UA}, params={"format": "json", **params}, timeout=20)
        if r.status_code == 429:
            time.sleep(2 * (attempt + 1))
            continue
        r.raise_for_status()
        return r.json()
    return {}


def _credit(meta: dict, page: dict, info: dict) -> str:
    artist = re.sub(r"<[^>]+>", "", meta.get("Artist", {}).get("value", "")).strip()[:60]
    lic = meta.get("LicenseShortName", {}).get("value", "")
    return f"{artist or 'Wikimedia Commons'} ({lic}) {info.get('descriptionurl', '')}"


def commons_videos(query: str, used: set) -> list[dict]:
    """Candidates [{src, seek, credit}] — 480p transcodes, so a 4K file never has to be downloaded."""
    pages = _commons_get({"action": "query", "generator": "search", "gsrnamespace": 6, "gsrlimit": 10,
                          "gsrsearch": f"{query} filetype:video", "prop": "videoinfo",
                          "viprop": "url|size|derivatives|extmetadata|duration"}).get("query", {}).get("pages", {})
    out = []
    for p in sorted(pages.values(), key=lambda p: p["index"]):
        v = p["videoinfo"][0]
        lic = v.get("extmetadata", {}).get("LicenseShortName", {}).get("value", "")
        der = {d.get("transcodekey"): d["src"] for d in v.get("derivatives", []) if d.get("src")}
        src = der.get("480p.vp9.webm") or der.get("360p.mpeg4.mov")
        dur = v.get("duration", 0)
        if p["title"] in used or not src or dur < 4 or not LICENSE_OK.match(lic) or SKIP_TITLE.search(p["title"]):
            continue
        used.add(p["title"])
        credit = _credit(v["extmetadata"], p, v)
        out.append({"src": src, "seek": dur * 0.2 if dur > 8 else 0, "credit": credit})
        if dur > 60:  # a long video gives a second, different shot
            out.append({"src": src, "seek": dur * 0.6, "credit": credit})
        return out
    return out


def commons_photo(query: str, dst: Path, used: set) -> str | None:
    pages = _commons_get({"action": "query", "generator": "search", "gsrnamespace": 6, "gsrlimit": 12,
                          "gsrsearch": f"{query} filetype:bitmap", "prop": "imageinfo",
                          "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1920}).get("query", {}).get("pages", {})
    for p in sorted(pages.values(), key=lambda p: p["index"]):
        i = p["imageinfo"][0]
        lic = i.get("extmetadata", {}).get("LicenseShortName", {}).get("value", "")
        if p["title"] in used or i["mime"] != "image/jpeg" or i["width"] < 1200 or not LICENSE_OK.match(lic):
            continue
        try:
            d = requests.get(i["thumburl"], headers={"User-Agent": UA}, timeout=30)
            d.raise_for_status()
        except requests.RequestException:
            continue
        dst.write_bytes(d.content)
        used.add(p["title"])
        return _credit(i["extmetadata"], p, i)
    return None


def _download(url: str, dst: Path) -> Path:
    with requests.get(url, stream=True, timeout=60, headers={"User-Agent": UA}) as r:
        r.raise_for_status()
        with open(dst, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
    return dst


def pexels_candidates(query: str, key: str, work: Path, tag: str) -> list[dict]:
    for portrait in (True, False):
        for v in broll._search(query, key, portrait):
            f = broll._pick_file(v)
            if f and v.get("duration", 0) >= 4:
                return [{"src": str(_download(f["link"], work / f"{tag}_px.mp4")), "seek": min(1.0, v["duration"] / 4),
                         "credit": "Pexels"}]
    return []


def pixabay_candidates(query: str, key: str, work: Path, tag: str) -> list[dict]:
    r = requests.get("https://pixabay.com/api/videos/", params={"key": key, "q": query, "per_page": 10}, timeout=20)
    r.raise_for_status()
    for h in r.json().get("hits", []):
        url = (h["videos"].get("medium") or h["videos"].get("small") or {}).get("url")
        if url and h.get("duration", 0) >= 4:
            return [{"src": str(_download(url, work / f"{tag}_pb.mp4")), "seek": 0.5, "credit": "Pixabay"}]
    return []


def local_candidates() -> list[dict]:
    d = ROOT / "assets" / "broll"
    return [{"src": str(p), "seek": 0, "credit": ""} for p in sorted(d.glob("*")) if p.suffix.lower() in broll.LOCAL_EXT]


def fetch_story(story: dict, work: Path, tag: str, used: set, want: int = 6) -> tuple[list[dict], set]:
    """→ ([{path, kind: clip|image, credit}], sources used)."""
    px, pb = os.environ.get("PEXELS_API_KEY"), os.environ.get("PIXABAY_API_KEY")
    cands, sources = [], set()
    for qi, q in enumerate(queries(story)):
        if len(cands) >= want + 2:
            break
        for name, fn in (("pexels", lambda: pexels_candidates(q, px, work, f"{tag}{qi}") if px else []),
                         ("pixabay", lambda: pixabay_candidates(q, pb, work, f"{tag}{qi}") if pb else []),
                         ("commons-video", lambda: commons_videos(q, used))):
            try:
                got = fn()
            except Exception as e:
                log.warning("%s '%s' failed: %s", name, q, str(e)[:150])
                continue
            if got:
                log.info("footage '%s' → %s (%d)", q, name, len(got))
                cands += got
                sources.add(name)
                break
    if not px and not pb:
        cands = (local_candidates() + cands)
    done = [(c, _segment(c["src"], c["seek"], work / f"{tag}_{i}.mp4")) for i, c in enumerate(cands)]  # one at a time
    items = [{"path": work / f"{tag}_{i}.mp4", "kind": "clip", "credit": c["credit"]}
             for i, (c, ok) in enumerate(done) if ok][:want]
    for q in queries(story):  # photos top the list up to 4 shots when clips are scarce
        if len(items) >= 4:
            break
        dst = work / f"{tag}_photo{len(items)}.jpg"
        try:
            credit = commons_photo(q, dst, used)
        except Exception as e:
            log.warning("photo '%s' failed: %s", q, str(e)[:150])
            continue
        if credit:
            items.append({"path": dst, "kind": "image", "credit": credit})
            sources.add("commons-photo")
    log.info("%s: %d clips + %d photos", tag, sum(i["kind"] == "clip" for i in items),
             sum(i["kind"] == "image" for i in items))
    return items, sources
