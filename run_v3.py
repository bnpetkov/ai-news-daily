#!/usr/bin/env python3
"""TEST v3 'wow' render of an existing script (no LLM call). Does not touch the daily pipeline.

  python run_v3.py --from-script output/2026-12-01/script.json          render + publish to videotheque
  python run_v3.py --from-script … --outdir /tmp/x --no-publish
  python run_v3.py --selftest
"""
import argparse
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from src import footage, music, render_v3, subtitles, tts, visuals
from run_daily import apply_cta
from src.render import section_spans
from src.util import ROOT, load_config, load_env, log, read_json, resolve_config, write_json

PUBLIER = Path.home() / "videotheque" / "publier.py"


def scene_changes(video: Path) -> int:
    r = subprocess.run(["ffmpeg", "-v", "info", "-i", str(video), "-vf", "select='gt(scene,0.25)',showinfo", "-an",
                        "-f", "null", "-"], capture_output=True, text=True)
    return len(re.findall(r"pts_time:", r.stderr))


def selftest():
    for a, b in ((0, 3.4), (0.15, 14.9), (10, 12.6), (0, 2.2), (5, 8.0)):
        starts = [a + 0.37 * k for k in range(int((b - a) / 0.37))]
        sh = render_v3.split_shots(a, b, starts, 1.5, 2.5)
        assert sh[0][0] == a and sh[-1][1] == b, sh
        assert all(y - x >= 1.5 - 1e-6 for x, y in sh) or len(sh) == 1, sh
        assert all(y - x <= 3.0 + 1e-6 for x, y in sh), sh
    tl = [{"section": "story1", "words": [{"w": w, "start": 1.0 + i * .9, "end": 1.3 + i * .9} for i, w in
                                           enumerate("Nvidia a gagné 52 milliards à Washington".split())]}]
    pops = render_v3.plan_pops(tl, {})
    assert [p["text"] for p in pops] == ["NVIDIA", "52 milliards", "WASHINGTON"], pops
    assert footage.queries({"sentences_en": ["Valve cancels its game festival"]})[0] == "video game"
    assert render_v3.counted("52", 0.5) == "26" and render_v3.counted("2027", 0.5) == "2027"
    assert render_v3.is_key("Amazon", "") and render_v3.is_key("626", "") and render_v3.is_key("open‑source", "a")
    assert not render_v3.is_key("Il", "bloque.") and render_v3.is_key("Ergo,", "publié")
    tl2 = [{"section": "hook", "words": [{"w": "a", "start": 0, "end": 1}]},
           {"section": "story1", "words": [{"w": "b", "start": 1.6, "end": 2}]}]
    assert render_v3.section_gaps(tl2) == [(1, 1.6)]
    clip = {"kind": "clip", "path": "x"}
    sh = render_v3.plan_shots({"v3": {"shot_min": 2, "shot_max": 3, "hook_min": .5, "hook_max": .9}},
                              [{"section": "story1", "start": 0.5, "end": 11.8,
                                "words": [{"w": "w", "start": t / 2, "end": t / 2 + .3}
                                                               for t in range(1, 24)]}], 12, {"story1": [clip]})
    assert [s["item"] is clip for s in sh].count(True) == 1 and len(sh) >= 4, sh  # never repeated
    assert all(a["item"].get("anim") != b["item"].get("anim") for a, b in zip(sh, sh[1:]) if a["item"].get("anim")), sh
    assert footage.clip_tag(Path("city-night_02.mp4")) == "city-night" and footage.clip_tag(Path("robot/a.mp4")) == "robot"
    assert footage.anims_for("google lets you opt out of ai training")[0] == "toggle"
    assert footage.anims_for("llama runs on encrypted data")[0] == "lock"
    print("selftest ok")


def build(cfg, script: dict, outdir: Path, publish: bool = True, title: str | None = None):
    """Render one episode with the v3 engine. Returns (video, total_seconds)."""
    outdir = Path(outdir).resolve()
    if (outdir / "video.mp4").exists():
        raise FileExistsError(f"{outdir / 'video.mp4'} already exists — not overwriting")
    work = outdir / "_work"
    work.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    apply_cta(cfg, script)
    voice, timeline, total = tts.build_voiceover(script, work, cfg)
    cues = subtitles.build_cues(timeline, cfg, "fr")
    subtitles.write_srt(cues, outdir / "subtitles_fr.srt")
    subtitles.write_ass(cues, work / "subs.ass", cfg, hook_end=0.0, key=render_v3.is_key)

    t1 = time.monotonic()
    media, sources, credits, used = {}, set(), [], set()
    for i, s in enumerate(script["stories"], 1):
        items, src = footage.fetch_story(s, work, f"s{i}", used)
        media[f"story{i}"] = items
        sources |= src
        credits += [x["credit"] for x in items if x["credit"]]
    t_footage = time.monotonic() - t1

    shots = render_v3.plan_shots(cfg, timeline, total, media)
    pops = render_v3.plan_pops(timeline, script)
    sfx = render_v3.make_sfx(ROOT / "brand" / "sfx")
    spans = {n: a for n, a, _ in section_spans(timeline, total)}
    events = [(s["start"] - 0.1, "slam" if s["punch"] else "whoosh") for s in shots[1:]]
    events += [(spans[n] + render_v3.TR, "slam") for n in spans if n.startswith("story")]
    events += [(p["t"], "pop") for p in pops]
    events += [(s["start"] + 0.3, "pop") for s in shots if s["item"]["kind"] == "screenshot"]
    render_v3.build_sfx(events, sfx, total, work / "sfx.wav")
    render_v3.beat_music(total, work / "bed.wav", script.get("date", "v3"))
    render_v3.boost_gaps(work / "bed.wav", render_v3.section_gaps(timeline))
    timer = visuals.timer_frames(cfg, total, work / "timer")
    visuals.outro_card(cfg, work / "outro.png")

    video, tmp = outdir / "video.mp4", work / "video.mp4"
    t2 = time.monotonic()
    render_v3.render(cfg, script, timeline, total, voice, work / "subs.ass", work / "bed.wav", work / "sfx.wav",
                     media, timer, work / "outro.png", shots, pops, tmp)
    t_render = time.monotonic() - t2
    tmp.rename(video)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", str(video), "-frames:v", "1",
                    str(outdir / "thumbnail.png")], check=True)
    write_json(outdir / "timeline.json", timeline)
    write_json(outdir / "shots.json", [{"section": s["section"], "start": round(s["start"], 2), "end": round(s["end"], 2),
                                        "kind": s["item"].get("anim") or s["item"]["kind"],
                                        "punch": s["punch"]} for s in shots])
    lines = [script["title_fr"], "", script.get("description", ""), "", "Sources :"]
    lines += [f"{i}. {s['headline_fr']} — {s['source']} : {s['url']}" for i, s in enumerate(script["stories"], 1)]
    if credits:
        lines += ["", "Images et vidéos :", *sorted(set(credits))]
    (outdir / "publish.txt").write_text("\n".join([*lines, "", " ".join(script.get("hashtags", []))]) + "\n",
                                        encoding="utf-8")
    n_scene = scene_changes(video)
    if publish:
        r = subprocess.run(["python3", str(PUBLIER), "ia-en-1-minute", str(video), title or cfg["v3"]["publish_title"]],
                           check=True, capture_output=True, text=True)
        m = re.search(r"OK → (.+)$", r.stdout.strip())
        if m:
            dest = Path(m.group(1))
            side = dest.with_suffix(".json")
            side_meta = read_json(side, {})
            side_meta["outdir"] = str(outdir)  # lets the vidéothèque's "Publier sur YouTube" button find video.mp4/publish.txt
            write_json(side, side_meta)
            videotheque_url = os.environ.get("VIDEOTHEQUE_URL", "http://192.168.1.103:8090")
            (outdir / "videotheque_url.txt").write_text(f"{videotheque_url}/video/ia-en-1-minute/{dest.name}")
    log.info("DONE ✔ %s | %.1fs | %d shots (planned cuts %d, ffmpeg scene-detect %d) | sources: %s | footage %.0fs, "
             "render %.0fs, total %.0fs", video, total, len(shots), len(shots) - 1, n_scene,
             ", ".join(sorted(sources)) or "none", t_footage, t_render, time.monotonic() - t0)

    return video, total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", type=Path, default=Path("config_v3.yaml"))
    ap.add_argument("--from-script", type=Path)
    ap.add_argument("--outdir", type=Path)
    ap.add_argument("--no-publish", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if not args.from_script:
        ap.error("--from-script is required")
    load_env()
    cfg = load_config(resolve_config(args.config))
    cfg["_avatar"] = None
    outdir = (args.outdir or ROOT / cfg["v3"]["output_dir"]).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(outdir / "run.log")])
    try:
        build(cfg, read_json(args.from_script), outdir, publish=not args.no_publish)
    except FileExistsError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
