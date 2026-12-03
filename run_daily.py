#!/usr/bin/env python3
"""Chrono IA — daily AI news video (formerly "IA en 1 minute") (French voice, subtitles in subtitles.language).

  python run_daily.py                 full run for today
  python run_daily.py --dry-run       news + script only (no audio/video)
  python run_daily.py --force         redo today's video
  python run_daily.py --from-script output/2026-11-20/script.json   render from an existing script
  python run_daily.py --config sante.yaml   another theme → output/<theme>/, data/history-<theme>.json,
                                            logs/<theme>-<day>.log  (theme = "theme" key of that config)
  python run_daily.py --from-script output/X/script.json --reuse-voice   re-render only: keep the existing
                                            _work/voice.wav + timeline.json (no LLM, no TTS)
"""
import argparse
import logging
import os
import shutil
import sys
import traceback
from pathlib import Path

from src import avatar, broll, fetch, music, notify, render, scriptgen, subtitles, tts, visuals
from src.util import (ROOT, duration, fixed_outro, french_date, load_config, load_env, log, now, read_json,
                      resolve_config, setup_paths, subtitle_lang, write_json)


def setup_logging(day: str, prefix: str = ""):
    (ROOT / "logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in (logging.StreamHandler(sys.stdout), logging.FileHandler(ROOT / "logs" / f"{prefix}{day}.log", encoding="utf-8")):
        h.setFormatter(fmt)
        root.addHandler(h)


def publish_text(script: dict) -> str:
    lines = [script["title_fr"], "", script.get("description", ""), "", "Sources :"]
    for i, s in enumerate(script["stories"], 1):
        lines.append(f"{i}. {s['headline_fr']} — {s['source']} : {s['url']}")
    if script.get("_broll_pexels"):
        lines += ["", "Vidéos d'illustration : Pexels"]
    elif script.get("_broll_pixabay"):
        lines += ["", "Vidéos d'illustration : Pixabay"]
    lines += ["", " ".join(script.get("hashtags", ["#IA", "#AI"]))]
    return "\n".join(lines) + "\n"


def meta(cfg, script: dict, total: float) -> dict:
    """Everything needed to publish the episode (read by the upload step; nothing is posted automatically)."""
    v = cfg["video"]
    return {
        "date": script.get("date"),
        "brand": v.get("brand"),
        "handle": v.get("handle"),
        "title": script["title_fr"],
        "description": publish_text(script),
        "hashtags": script.get("hashtags", []),
        "sources": [{"source": s["source"], "url": s["url"]} for s in script["stories"]],
        "duration": round(total, 1),
        "llm": script.get("_llm"),
        # AI presenter → tick "Altered or synthetic content" on YouTube / "AI-generated" on TikTok & Instagram
        "synthetic_content": bool(v.get("synthetic_content", bool(cfg.get("_avatar")))),
        "status": "draft",
    }


def apply_cta(cfg, script: dict):
    """Same closing line in every episode, whatever the LLM wrote."""
    outro = fixed_outro(cfg)
    if outro:
        script["outro_fr"] = outro[0]
        script["outro_en"] = outro[1] or script.get("outro_en", "")


def make_video(cfg, script: dict, outdir: Path, date_fr: str, reuse_voice: bool = False):
    work = outdir / "_work"
    work.mkdir(parents=True, exist_ok=True)
    apply_cta(cfg, script)
    if reuse_voice:
        voice, tl = work / "voice.wav", outdir / "timeline.json"
        if not (voice.exists() and tl.exists()):
            raise FileNotFoundError(f"--reuse-voice needs {voice} and {tl}")
        timeline = read_json(tl)
        total = max(timeline[-1]["end"] + 0.6, duration(voice))
        log.info("reusing voice-over %s (%.1fs) — no TTS", voice, total)
    else:
        voice, timeline, total = tts.build_voiceover(script, work, cfg)
    spans = render.section_spans(timeline, total)
    hook_end = spans[0][2] if spans and spans[0][0] == "hook" else 0.0
    cues = {lang: subtitles.build_cues(timeline, cfg, lang) for lang in subtitles.srt_languages(cfg)}
    for lang, c in cues.items():
        subtitles.write_srt(c, outdir / f"subtitles_{lang}.srt")
    burn = subtitle_lang(cfg)
    ass = work / f"subtitles_{burn}.ass"
    subtitles.write_ass(cues[burn], ass, cfg, hook_end=hook_end)
    layers = visuals.build_cards(cfg, script, date_fr, work, total)
    clips = broll.fetch_all(cfg, script, spans, work)
    avatar_files = avatar.build(cfg, voice, total, work) if cfg.get("_avatar") else None
    mus = None
    m = cfg["video"].get("music", "auto")
    if m == "auto":
        mus = music.generate(total, work / "music.wav", seed_text=script.get("date", ""))
    elif m:
        mus = ROOT / m
    video = outdir / "video.mp4"
    sfx = music.whoosh(work / "whoosh.wav") if cfg["video"].get("sfx", True) else None
    render.render(cfg, layers, timeline, total, voice, ass, video, music=mus, broll=clips, avatar=avatar_files,
                  sfx=sfx)
    script["_broll_used"] = bool(clips)
    script["_broll_pexels"] = bool(clips) and bool(os.environ.get("PEXELS_API_KEY"))
    script["_broll_pixabay"] = bool(clips) and not os.environ.get("PEXELS_API_KEY") and bool(os.environ.get("PIXABAY_API_KEY"))
    render.thumbnail(video, outdir / "thumbnail.png")
    write_json(outdir / "timeline.json", timeline)
    return video, total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--from-script", type=Path)
    ap.add_argument("--llm", choices=["claude_cli", "anthropic_api", "ollama"],
                    help="override llm.backend for this run (e.g. to compare with --dry-run)")
    ap.add_argument("--config", type=Path, help="config file (default: config.yaml)")
    ap.add_argument("--keep-work", action="store_true", help="keep intermediate files")
    ap.add_argument("--engine", choices=["v2", "v3"], help="render engine (default: config video.engine, else v2)")
    ap.add_argument("--no-publish", action="store_true", help="v3: do not upload to the vidéothèque")
    ap.add_argument("--reuse-voice", action="store_true",
                    help="with --from-script: reuse _work/voice.wav + timeline.json next to the script (no TTS)")
    args = ap.parse_args()

    load_env()
    config_path = resolve_config(args.config)
    cfg = load_config(config_path)
    paths = setup_paths(cfg, config_path)
    if args.llm:
        cfg["llm"]["backend"] = args.llm
    today = now(cfg)
    day = today.strftime("%Y-%m-%d")
    date_fr = french_date(today)
    setup_logging(day, paths["log_prefix"])
    if paths["theme"]:
        log.info("theme %s (config %s)", paths["theme"], config_path)
    if args.reuse_voice and not args.from_script:
        ap.error("--reuse-voice only works with --from-script")
    avatar.setup(cfg)
    outdir = paths["output"] / day

    if (outdir / "video.mp4").exists() and not (args.force or args.dry_run or args.from_script):
        log.info("video for %s already exists (use --force to redo)", day)
        return 0
    outdir.mkdir(parents=True, exist_ok=True)

    try:
        if args.from_script:
            script = read_json(args.from_script)
            outdir = args.from_script.resolve().parent
        else:
            articles = fetch.collect(cfg)
            write_json(outdir / "candidates.json", articles)
            if len(articles) < cfg["news"]["min_stories"]:
                log.error("not enough fresh news (%d) — no video today", len(articles))
                return 2
            try:
                script = scriptgen.write_script(cfg, articles, date_fr)
            except Exception as e:
                fb = cfg["llm"].get("fallback")
                if not fb or fb == cfg["llm"]["backend"]:
                    raise
                log.warning("%s failed (%s) → falling back to %s", cfg["llm"]["backend"], e, fb)
                cfg["llm"]["backend"] = fb
                script = scriptgen.write_script(cfg, articles, date_fr)
            script["date"] = day
            script["_llm"] = cfg["llm"]["backend"]
            write_json(outdir / "script.json", script)
            log.info("script by %s: %s", script["_llm"], script["title_fr"])
            if args.dry_run:
                print("\n" + script["hook_fr"])
                for i, st in enumerate(script["stories"], 1):
                    print(f"\n[{i}] {st['headline_fr']} ({st['source']})  {st.get('key_figure') or ''}")
                    print("    " + " ".join(st["sentences_fr"]))
                print("\n" + script["outro_fr"])
                print(f"\n→ {scriptgen.word_count(script)} mots · écrit par {script['_llm']}\n")
                return 0

        engine = args.engine or cfg["video"].get("engine", "v2")

        def render_episode(scr):
            if engine == "v3":
                import run_v3                                   # v3 "wow" engine (footage + procedural animations)
                if (outdir / "video.mp4").exists():
                    (outdir / "video.mp4").unlink()
                return run_v3.build(cfg, scr, outdir, publish=not (args.no_publish or args.dry_run),
                                    title=f"Chrono IA · {scr['title_fr']}")
            return make_video(cfg, scr, outdir, date_fr, reuse_voice=args.reuse_voice)

        try:
            video, total = render_episode(script)
        except tts.TooLong as e:
            if args.from_script:
                raise
            log.warning("%s → asking for a shorter script", e)
            script = scriptgen.write_script(cfg, articles, date_fr, shorter=True)
            script["date"] = day
            write_json(outdir / "script.json", script)
            video, total = render_episode(script)

        (outdir / "publish.txt").write_text(publish_text(script), encoding="utf-8")
        write_json(outdir / "meta.json", meta(cfg, script, total))
        if not args.from_script:
            fetch.save_history(cfg, script["stories"])
        if not args.keep_work:
            shutil.rmtree(outdir / "_work", ignore_errors=True)
        log.info("DONE ✔ %s (%.1fs)", video, total)
        url_file = outdir / "videotheque_url.txt"
        link = url_file.read_text().strip() if url_file.is_file() else os.environ.get("VIDEOTHEQUE_URL")
        notify.notify(f"{script['title_fr']}\n{link or ''}".strip(), title="Chrono IA — vidéo prête", link=link)
        return 0
    except Exception as e:
        log.error("FAILED: %s\n%s", e, traceback.format_exc())
        log_file = ROOT / "logs" / f"{paths['log_prefix']}{day}.log"
        try:
            tail = "\n".join(log_file.read_text(encoding="utf-8").splitlines()[-15:])
        except Exception:
            tail = ""
        notify.notify(f"{e}\n\n{tail}".strip(), title="Chrono IA — échec du rendu")
        return 1


if __name__ == "__main__":
    sys.exit(main())
