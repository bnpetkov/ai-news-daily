#!/usr/bin/env python3
"""TEST v2 episode: other news than today's, a shot every 2–4 s. Does not touch the daily pipeline.

  python run_v2.py                                  full run + publish to videotheque
  python run_v2.py --outdir /tmp/x --no-publish     trial run
  python run_v2.py --selftest
"""
import argparse
import logging
import re
import subprocess
import sys
import time
from difflib import SequenceMatcher
from pathlib import Path

from scripts import fetch, music, render_v2, scriptgen, subtitles, tts
from scripts.util import (ROOT, fixed_outro, french_date, load_config, load_env, log, now, read_json, resolve_config,
                          write_json)

PUBLIER = Path.home() / "videotheque" / "publier.py"


def v2_prompt() -> str:
    p = scriptgen.PROMPT
    for old, new in (
        ('"title_fr": "titre de l\'épisode",', '"title_fr": "titre de l\'épisode",\n  "hook_big": "...", "hook_big_label": "...",'),
        ('"broll_query_en": "..."}}', '"broll_query_en": "...", "punch_fr": "...", "visual_queries_en": ["...", "...", "..."]}}'),
        ("{extra}", """RÈGLES SUPPLÉMENTAIRES (format très rythmé)
- Mets en PREMIER l'actualité qui contient le fait le plus surprenant.
- hook_fr : ce fait, dit de façon percutante en 10 mots maximum. Pas de « Aujourd'hui » ni de question vague.
- hook_big : affiché en géant, 10 caractères maximum. De préférence un CHIFFRE (prix, pourcentage, durée, quantité) :
  choisis en premier une actualité qui en a un. Sinon un mot choc très concret (jamais « EN DIRECT », « INFO »).
- hook_big_label : 6 mots maximum qui l'expliquent.
- Pour hook_big et key_figure : uniquement des chiffres écrits dans les articles. Cherche des actualités chiffrées.
- punch_fr : 2 à 4 mots chocs affichés à l'écran.
- visual_queries_en : 3 requêtes DIFFÉRENTES de 2 mots anglais, objets ou lieux concrets et photographiables
  (ex. "server room", "robot arm", "courtroom interior"), pour une banque de photos.
- Vise environ 125 mots. Phrases très courtes.
{extra}""")):
        assert old in p, old
        p = p.replace(old, new, 1)
    return p


def used_stories() -> list[dict]:
    """Every story of every past episode (old and new layout) + the history file."""
    old = ROOT.parent
    used = list((read_json(old / "data" / "history.json", {}) or {}).get("used", []))
    files = [*old.glob("output/*/script.json"), *ROOT.glob("episodes/ai/*/script.json"),
             *ROOT.glob("episodes/ai/*/script/script_fr.json")]
    for f in files:
        for s in (read_json(f, {}) or {}).get("stories", []):
            used.append({"url": s.get("url", ""), "title": s.get("headline_fr", "")})
    return used


def exclude(articles: list[dict], used: list[dict], regex: str) -> list[dict]:
    urls = {fetch._norm_url(u["url"]) for u in used if u.get("url")}
    titles = [fetch._key(u.get("title", "")) for u in used if u.get("title")]
    banned = re.compile(regex, re.I)
    return [a for a in articles
            if fetch._norm_url(a["url"]) not in urls
            and not banned.search(f"{a['title']} {a['summary'][:250]} {a['url']}")
            and not any(SequenceMatcher(None, fetch._key(a["title"]), t).ratio() > 0.6 for t in titles)]


def write_script(cfg: dict, outdir: Path, date_fr: str) -> dict:
    cfg["_paths"] = {"history": outdir / "no-history.json"}  # production history is neither read here nor written
    used = used_stories()
    articles = exclude(fetch.collect(cfg), used, cfg["v2"]["exclude_regex"])[:40]
    write_json(outdir / "candidates.json", articles)
    log.info("%d candidates after excluding %d used stories", len(articles), len(used))
    if len(articles) < cfg["news"]["stories_per_video"]:
        raise RuntimeError("not enough fresh news")
    recent = "; ".join(u["title"] for u in used[-15:] if u.get("title"))
    scriptgen.PROMPTS["v2"] = v2_prompt().replace(
        "{extra}", "- Sujets DÉJÀ traités, à ne pas reprendre : " + recent.replace("{", "").replace("}", "") + "\n{extra}")
    banned = re.compile(cfg["v2"]["exclude_regex"], re.I)
    for _ in range(2):
        script = scriptgen.write_script(cfg, articles, date_fr)
        said = " ".join(s["headline_fr"] + " " + " ".join(s["sentences_fr"]) for s in script["stories"])
        if not banned.search(said):
            break
        log.warning("script mentions an excluded topic: %s", banned.search(said).group(0))
    else:
        raise RuntimeError("script keeps using an excluded topic")
    script.setdefault("hook_big", "IA")
    script["hook_big"] = script["hook_big"] or "IA"
    return script


def selftest():
    for d in (2.0, 3.4, 4.0, 7.3, 15.0):
        parts = render_v2.split(1.0, 1.0 + d, 3.5)
        assert abs(parts[-1][1] - 1.0 - d) < 1e-6 and all(b - a <= 3.5 + 1e-6 for a, b in parts), parts
    used = [{"url": "https://www.a.com/x/", "title": "Old story"}]
    arts = [{"url": u, "title": t, "summary": ""} for u, t in
            (("https://a.com/x", "Other words"), ("https://b.com/1", "Nvidia ships"), ("https://b.com/2", "Fresh robot news"))]
    assert [a["url"] for a in exclude(arts, used, "nvidia")] == ["https://b.com/2"]
    assert render_v2.counting("2027", 0.5) == "2027" and render_v2.counting("40 %", 0.5) == "20 %"
    v2_prompt()
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", type=Path, default=Path("config/config_v2.yaml"))
    ap.add_argument("--outdir", type=Path)
    ap.add_argument("--from-script", type=Path)
    ap.add_argument("--no-publish", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    load_env()
    cfg = load_config(resolve_config(args.config))
    cfg["_avatar"] = None
    outdir = (args.outdir or ROOT / cfg["v2"]["output_dir"]).resolve()
    if (outdir / "video.mp4").exists():
        sys.exit(f"{outdir / 'video.mp4'} already exists — not overwriting")
    work = outdir / "_work"
    work.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(outdir / "run.log")])
    t0, today = time.monotonic(), now(cfg)
    if args.from_script:
        script = read_json(args.from_script)
    else:
        script = write_script(cfg, outdir, french_date(today))
        script["date"], script["_llm"] = today.strftime("%Y-%m-%d"), cfg["llm"]["backend"]
    if fixed_outro(cfg):
        script["outro_fr"], script["outro_en"] = fixed_outro(cfg)
    write_json(outdir / "script.json", script)
    voice, timeline, total = tts.build_voiceover(script, work, cfg)
    cues = {l: subtitles.build_cues(timeline, cfg, l) for l in ("fr", "en")}
    for lang, c in cues.items():
        subtitles.write_srt(c, outdir / f"subtitles_{lang}.srt")
    subtitles.write_ass(cues["en"], work / "subs.ass", cfg)
    media, credits = render_v2.fetch_media(script, work)
    bed = music.generate(total, work / "music.wav", seed_text="v2", bpm=112)
    tmp = work / "video.mp4"  # video.mp4 appears only when complete
    shots = render_v2.render(cfg, script, timeline, total, voice, work / "subs.ass", bed, media, work, tmp)
    video = outdir / "video.mp4"
    tmp.rename(video)
    write_json(outdir / "timeline.json", timeline)
    write_json(outdir / "shots.json", [{k: (str(s[k]) if k == "media" else s[k])
                                        for k in ("kind", "section", "start", "end", "media")} for s in shots])
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", str(video), "-frames:v", "1",
                    str(outdir / "thumbnail.png")], check=True)
    lines = [script["title_fr"] + " — TEST v2", "", script.get("description", ""), "", "Sources :"]
    lines += [f"{i}. {s['headline_fr']} — {s['source']} : {s['url']}" for i, s in enumerate(script["stories"], 1)]
    if script.get("_broll_used"):
        lines += ["", "Vidéos d'illustration : Pexels"]
    if credits:
        lines += ["", "Photos :", *credits]
    (outdir / "publish.txt").write_text("\n".join([*lines, "", " ".join(script.get("hashtags", []))]) + "\n",
                                        encoding="utf-8")
    if not args.no_publish:
        subprocess.run(["python3", str(PUBLIER), "ia-en-1-minute", str(video), cfg["v2"]["publish_title"]], check=True)
    log.info("DONE ✔ %s (%.1fs video, %d shots, run took %.0fs)", video, total, len(shots), time.monotonic() - t0)


if __name__ == "__main__":
    main()
