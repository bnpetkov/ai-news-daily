"""Step 6 — assemble everything with ffmpeg.

Layers (bottom → top): animated gradient · B-roll (optional) · drifting particles ·
title cards (cross-fade + eased slide between scenes) · Chrono IA emblem intro · animated key figures · light sweep at
each scene change · avatar presenter (optional, src/avatar.py) · gradient progress bar · karaoke subtitles.
Audio: voice (-14 LUFS) + constant subtle music bed (video.music_lufs, default -28 LUFS).
"""
import time
from pathlib import Path

from . import avatar as avatar_mod
from .render_spans import section_spans  # noqa: F401  (re-exported)
from .util import ROOT, log, run

FADE = 0.3
SCREEN_FPS = 10
SWEEP = 0.55  # seconds for the light band to cross the screen




def _esc(p: Path) -> str:
    return str(p).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace(",", "\\,")


def render(cfg, layers: dict, timeline, total: float, voice: Path, ass: Path, out: Path,
           music: Path | None = None, broll: dict | None = None, avatar: dict | None = None,
           sfx: Path | None = None):
    v = cfg["video"]
    W, H, fps = v["width"], v["height"], v["fps"]
    cols = v["colors"]["bg"]
    spans = section_spans(timeline, total)
    cards, figures, part = layers["cards"], layers["figures"], layers["particles"]
    broll = broll or {}
    X = float(v.get("transition", 0.45))  # total scene-change time: half to leave, half to arrive

    inputs: list[str] = []
    idx = 0

    def add(*args):
        nonlocal idx
        inputs.extend(args)
        idx += 1
        return idx - 1

    bg = add("-f", "lavfi", "-i",
             f"gradients=s={W}x{H}:r={fps}:d={total:.3f}:speed=0.008:type=linear:n={len(cols)}:"
             + ":".join(f"c{i}={c}" for i, c in enumerate(cols)))
    f = [f"[{bg}:v]format=yuv420p,vignette=PI/5[L0]"]
    last = "L0"

    def overlay(src_label, a, b, x="0", y="0"):
        nonlocal last
        out_l = f"L{len(f)}"
        f.append(f"[{last}][{src_label}]overlay=x={x}:y={y}:eof_action=pass:"
                 f"enable='between(t,{a:.3f},{b:.3f})'[{out_l}]")
        last = out_l

    # B-roll (hook + stories): one ready-made fast-cut clip per section (src/broll.py), lightly graded,
    # with a vertical shade (scrim) on top so titles and subtitles stay readable
    for name, a, b in spans:
        if name in broll:
            k = add("-i", str(broll[name]))
            d = b - a
            fin = "" if name == "hook" else "fade=t=in:st=0:d=0.25:alpha=1,"   # the hook starts on picture, no black frame
            f.append(f"[{k}:v]scale={W}:{H},fps={fps},drawbox=x=0:y=0:w=iw:h=ih:color=black@0.18:t=fill,format=yuva420p,"
                     f"{fin}fade=t=out:st={max(0, d - 0.25):.3f}:d=0.25:alpha=1,"
                     f"setpts=PTS-STARTPTS+{a:.3f}/TB[br{k}]")
            overlay(f"br{k}", a, b)
    if broll and layers.get("scrim"):
        k = add("-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", str(layers["scrim"]))
        f.append(f"[{k}:v]format=rgba[scr]")
        overlay("scr", 0, total)

    # drifting particles over the whole video
    k = add("-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", str(part))
    f.append(f"[{k}:v]format=rgba[pt]")
    overlay("pt", 0, total, y=f"'-mod(t*22,{H})'")

    # title cards: outgoing drifts up + fades (ease-in), then incoming rises + fades in (ease-out).
    # Sequential, not overlapping (two cards at half opacity = unreadable double text);
    # the light sweep covers the cut.
    last_i = len(spans) - 1
    for i, (name, a, b) in enumerate(spans):
        d = b - a
        fin = X / 2 if i > 0 else FADE
        fout = X / 2 if i < last_i else FADE
        move = (f"if(lt(t,{a + fin:.3f}),110*pow(1-(t-{a:.3f})/{fin:.3f},3),"
                f"if(gt(t,{b - fout:.3f}),-90*pow((t-{b - fout:.3f})/{fout:.3f},2),0))")
        k = add("-loop", "1", "-framerate", str(fps), "-t", f"{d:.3f}", "-i", str(cards[name]))
        f.append(f"[{k}:v]format=rgba,fade=t=in:st=0:d={fin:.3f}:alpha=1,"
                 f"fade=t=out:st={max(0, d - fout):.3f}:d={fout:.3f}:alpha=1,"
                 f"setpts=PTS-STARTPTS+{a:.3f}/TB[cd{k}]")
        overlay(f"cd{k}", a, b, y=f"'{move}'")

        # Chrono IA emblem drawing itself on the hook (moves with its card, then holds)
        if name == "hook" and layers.get("logo"):
            pattern, n, lx, ly = layers["logo"]
            k3 = add("-framerate", str(fps), "-i", str(pattern))
            hold = max(0.1, d - n / fps)
            f.append(f"[{k3}:v]format=rgba,tpad=stop_mode=clone:stop_duration={hold:.3f},"
                     f"fade=t=out:st={max(0, d - fout):.3f}:d={fout:.3f}:alpha=1,"
                     f"setpts=PTS-STARTPTS+{a:.3f}/TB[lg{k3}]")
            overlay(f"lg{k3}", a, b, x=str(lx), y=f"'{ly}+{move}'")

        # animated app window with the story points (v4 "screens" layout)
        if name in layers.get("screens", {}):
            pattern, n, sx, sy = layers["screens"][name]
            ks = add("-framerate", str(SCREEN_FPS), "-i", str(pattern))
            hold = max(0.1, d - n / SCREEN_FPS)
            f.append(f"[{ks}:v]format=rgba,fps={fps},tpad=stop_mode=clone:stop_duration={hold:.3f},"
                     f"fade=t=out:st={max(0, d - fout):.3f}:d={fout:.3f}:alpha=1,"
                     f"setpts=PTS-STARTPTS+{a:.3f}/TB[scr{ks}]")
            overlay(f"scr{ks}", a, b, x=str(sx), y=f"'{sy}+{move}'")

        # key figure counting up (moves with its card)
        if name in figures:
            pattern, n, fy = figures[name]
            k2 = add("-framerate", str(fps), "-i", str(pattern))
            hold = max(0.1, d - n / fps)
            f.append(f"[{k2}:v]format=rgba,tpad=stop_mode=clone:stop_duration={hold:.3f},"
                     f"fade=t=out:st={max(0, d - fout):.3f}:d={fout:.3f}:alpha=1,"
                     f"setpts=PTS-STARTPTS+{a:.3f}/TB[fg{k2}]")
            overlay(f"fg{k2}", a, b, y=f"'{fy}+{move}'")

    # light sweep across the screen at every scene change
    if layers.get("sweep"):
        for _, a0, _ in spans[1:]:
            t0 = a0 - SWEEP / 2
            k = add("-loop", "1", "-framerate", str(fps), "-t", f"{SWEEP:.3f}", "-i", str(layers["sweep"]))
            f.append(f"[{k}:v]format=rgba,setpts=PTS-STARTPTS+{t0:.3f}/TB[sw{k}]")
            overlay(f"sw{k}", t0, t0 + SWEEP, x=f"'-w+(W+w)*(t-{t0:.3f})/{SWEEP:.3f}'")

    # avatar presenter: circle cut-out over a voice-driven glow ring, slow breathing zoom;
    # big + centred during the hook, then glides to the bottom-centre (subtitles sit above it)
    av = cfg.get("_avatar")
    if av and avatar:
        S, R, P = av["S"], av["R"], av["P"]
        k = add("-framerate", str(fps), "-i", str(avatar["ring"]))
        f.append(f"[{k}:v]format=rgba[avr]")
        if av["is_video"]:  # looping video → circle via alpha mask + outline
            k = add("-stream_loop", "-1", "-t", f"{total:.3f}", "-i", str(av["file"]))
            f.append(f"[{k}:v]fps={fps},scale={S}:{S}:force_original_aspect_ratio=increase,crop={S}:{S},"
                     f"format=rgba[avv]")
            km = add("-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", str(avatar["mask"]))
            kb = add("-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", str(avatar["border"]))
            f.append(f"[{km}:v]format=gray[avm]")
            f.append(f"[{kb}:v]format=rgba[avb]")
            f.append("[avv][avm]alphamerge[ava]")
            f.append("[ava][avb]overlay=0:0:format=rgb[avc]")
        else:
            k = add("-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", str(avatar["cutout"]))
            f.append(f"[{k}:v]format=rgba[avc]")
        hook_end = spans[0][2] if spans and spans[0][0] == "hook" else 0.0
        hs, breath = avatar_mod.HOOK_SCALE, f"(1+{avatar_mod.BREATH}*sin(2*PI*t/{avatar_mod.BREATH_PERIOD}))"
        if av.get("mode") == "pop":
            # on the hook (big, under the title), the first seconds of each story and the outro (bottom);
            # grows in / shrinks out, so the position change after the hook happens while it is invisible
            wins = avatar_mod.windows(av, spans, total)
            env = avatar_mod.envelope_expr(wins)
            big = f"if(lt(t,{hook_end:.3f}),{hs},1)"
            z = f"max(0.02,{breath}*{big}*{env})"
            f.append(f"[avr][avc]overlay={R}:{R}:format=rgb:shortest=1,format=rgba,"
                     f"scale=w='max(2,trunc({P}*{z}/2)*2)':h='max(2,trunc({P}*{z}/2)*2)':eval=frame[avf]")
            out_l = f"L{len(f)}"
            f.append(f"[{last}][avf]overlay=x='{av['cx']:.1f}-w/2':"
                     f"y='if(lt(t,{hook_end:.3f}),{av['hook_cy']:.1f},{av['cy']:.1f})-h/2':eval=frame:"
                     f"eof_action=pass:enable='gt({env},0.01)'[{out_l}]")
            last = out_l
            log.info("avatar pop windows: %s", ", ".join(f"{a:.1f}–{b:.1f}s" for a, b in wins))
        else:
            # always on screen: big + centred during the hook, then glides to the bottom-centre
            t0, mv = hook_end - 0.1, avatar_mod.MOVE
            p_ = f"clip((t-{t0:.3f})/{mv},0,1)"
            e = f"(({p_})*({p_})*(3-2*({p_})))"  # smoothstep 0 → 1
            z = f"{breath}*({hs}+{1 - hs:.3f}*{e})"
            f.append(f"[avr][avc]overlay={R}:{R}:format=rgb:shortest=1,format=rgba,"
                     f"fade=t=in:st=0:d={FADE}:alpha=1,"
                     f"scale=w='trunc({P}*{z}/2)*2':h='trunc({P}*{z}/2)*2':eval=frame[avf]")
            overlay("avf", 0, total, x=f"'{av['cx']:.1f}-w/2'",
                    y=f"'{av['hook_cy']:.1f}+{av['cy'] - av['hook_cy']:.1f}*{e}-h/2'")

    # chronometer ring (top right): remaining seconds, red arc shrinking
    if layers.get("timer"):
        pattern, n, tx, ty = layers["timer"]
        k = add("-framerate", "10", "-i", str(pattern))
        f.append(f"[{k}:v]format=rgba,fps={fps}[tmr]")
        overlay("tmr", 0, total, x=str(tx), y=str(ty))

    # progress bar: faint track + gradient fill sliding in from the left, glowing head = "now"
    f.append(f"[{last}]drawbox=x=0:y=0:w=iw:h=10:color=white@0.14:t=fill[pbt]")
    last = "pbt"
    if layers.get("progress"):
        prog, pad = layers["progress"]
        k = add("-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", str(prog))
        f.append(f"[{k}:v]format=rgba[pb]")
        overlay("pb", 0, total, x=f"'-{W}+{W}*t/{total:.3f}'", y=str(-pad))
    f.append(f"[{last}]ass='{_esc(ass)}':fontsdir='{_esc(ROOT / 'assets' / 'fonts')}'[vout]")

    # audio: voice + constant music bed at a fixed loudness (no ducking → pauses are never silent)
    # + a whoosh just before every scene change
    vi = add("-i", str(voice))
    labels = [f"[{vi}:a]"]
    if music and Path(music).exists():
        mi = add("-stream_loop", "-1", "-i", str(music))
        lufs = float(v.get("music_lufs", -28))
        f.append(f"[{mi}:a]atrim=0:{total + 1:.3f},aformat=channel_layouts=stereo,lowpass=f=4200,"
                 f"loudnorm=I={lufs}:LRA=7:TP=-9,aresample=48000,"
                 f"afade=t=in:d=1.0,afade=t=out:st={max(0, total - 1.5):.3f}:d=1.5[mu]")
        labels.append("[mu]")
    if sfx and Path(sfx).exists():
        for j, (_, a0, _) in enumerate(spans[1:]):
            si = add("-i", str(sfx))
            ms = max(0, int((a0 - 0.40) * 1000))
            f.append(f"[{si}:a]aformat=channel_layouts=stereo,aresample=48000,volume=0.22,adelay={ms}|{ms}[wh{j}]")
            labels.append(f"[wh{j}]")
    if len(labels) > 1:
        f.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:normalize=0,alimiter=limit=0.95[aout]")
        amap = "[aout]"
    else:
        amap = f"{vi}:a"

    cmd = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(f),
           "-map", "[vout]", "-map", amap, "-t", f"{total:.3f}",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", str(v["crf"]), "-pix_fmt", "yuv420p",
           "-r", str(fps), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    log.info("rendering %s (%.1fs, %d sections, %d b-roll, music: %s, avatar: %s)",
             out.name, total, len(spans), len(broll),
             f"{v.get('music_lufs', -28)} LUFS" if music else "no", "yes" if (av and avatar) else "no")
    t_start = time.monotonic()
    run(cmd)
    log.info("ffmpeg render took %.1fs", time.monotonic() - t_start)


def thumbnail(video: Path, out: Path, at: float = 1.2):
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{at}", "-i", str(video), "-frames:v", "1", str(out)])
