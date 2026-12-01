"""Step 6 — assemble everything with ffmpeg.

Layers (bottom → top): animated gradient · B-roll (optional) · drifting particles ·
title cards (cross-fade + eased slide between scenes) · animated key figures · light sweep at
each scene change · avatar presenter (optional, src/avatar.py) · gradient progress bar · karaoke subtitles.
Audio: voice (-14 LUFS) + constant subtle music bed (video.music_lufs, default -28 LUFS).
"""
import time
from pathlib import Path

from . import avatar as avatar_mod
from .util import ROOT, log, run

FADE = 0.3
SWEEP = 0.55  # seconds for the light band to cross the screen


def section_spans(timeline: list[dict], total: float) -> list[tuple[str, float, float]]:
    order, starts = [], {}
    for seg in timeline:
        if seg["section"] not in starts:
            order.append(seg["section"])
            starts[seg["section"]] = seg["start"]
    spans = []
    for i, name in enumerate(order):
        a = 0.0 if i == 0 else starts[name] - 0.15
        b = total if i == len(order) - 1 else starts[order[i + 1]] - 0.15
        spans.append((name, max(0.0, a), b))
    return spans


def _esc(p: Path) -> str:
    return str(p).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace(",", "\\,")


def render(cfg, layers: dict, timeline, total: float, voice: Path, ass: Path, out: Path,
           music: Path | None = None, broll: dict | None = None, avatar: dict | None = None):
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

    # B-roll behind each story (darkened so text stays readable)
    for name, a, b in spans:
        if name in broll:
            k = add("-stream_loop", "-1", "-t", f"{b - a:.3f}", "-i", str(broll[name]))
            d = b - a
            f.append(f"[{k}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={fps},"
                     f"eq=brightness=-0.12:saturation=0.85,drawbox=x=0:y=0:w=iw:h=ih:color=black@0.42:t=fill,format=yuva420p,"
                     f"fade=t=in:st=0:d=0.4:alpha=1,fade=t=out:st={max(0, d - 0.4):.3f}:d=0.4:alpha=1,"
                     f"setpts=PTS-STARTPTS+{a:.3f}/TB[br{k}]")
            overlay(f"br{k}", a, b)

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
    # NEW: avatar only appears at hook intro, story transitions, and outro - NOT continuously
    av = cfg.get("_avatar")
    if av and avatar:
        S, R, P = av["S"], av["R"], av["P"]
        accent = cfg["video"]["colors"]["accent"]
        accent2 = cfg["video"]["colors"]["accent2"]

        # Build enable timestamps based on section spans
        # Avatar appears: hook intro (first 2-3s), then at each story transition/outro
        # We'll use enable strings that reference section boundaries

        # First, determine section boundaries
        section_times = []
        for idx, (sname, sa, sb) in enumerate(spans):
            section_times.append((sa, sb, sname))

        # For each section, create an overlay that appears during that section
        # but only for avatar sections (hook + stories + outro)
        # We build one overlay per avatar appearance

        # Hook section (first span if it's "hook")
        hook_section = None
        for sa, sb, sname in section_times:
            if sname == "hook":
                hook_section = (sa, sb)
                break

        # Build avatar overlays for each relevant section
        avatar_overlay_parts = []

        if hook_section:
            hook_sa, hook_sb = hook_section
            # Avatar during hook: use enable='between(t,{hook_sa},{hook_sb})'
            # But we want it only at the very beginning, so limit to first ~3s
            hook_enable = f"between(t,{hook_sa:.3f},{min(hook_sa + 3.0, hook_sb:.3f)})"
            k = add("-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", str(avatar["cutout"]))
            f.append(f"[{k}:v]format=rgba")
            # Apply enable and basic positioning for hook
            avatar_overlay_parts.append(f"[{k}:v]enable='{hook_enable}'")

        # Story sections and outro - avatar re-appears at transitions
        # We'll add avatar overlay for each story/outro span with a brief appearance
        for si, (sname, sa, sb) in enumerate(section_times):
            if sname in ("hook", "story", "outro"):
                # Avatar appears briefly at the start of each section
                # Duration: 1 second at the beginning of each section
                app_dur = 1.0
                if si < len(section_times) - 1:
                    next_sa = section_times[si + 1][0]
                else:
                    next_sa = total

                # Start avatar app at section start, end 1s later or at section start of next
                app_end = min(sa + app_dur, next_sa)

                if app_end > sa:  # only if there's time
                    app_enable = f"between(t,{sa:.3f},{app_end:.3f})"
                    k = add("-loop", "1", "-framerate", str(fps), "-t", f"{app_dur:.3f}", "-i", str(avatar["cutout"]))
                    f.append(f"[{k}:v]format=rgba")
                    avatar_overlay_parts.append(f"[{k}:v]enable='{app_enable}'")

        # Combine all avatar overlay parts into the final overlay
        # Position: bottom-center with breathing zoom
        # Use the last avatar overlay part for positioning, or the first if only one
        if avatar_overlay_parts:
            # Get the last overlay part (it has the enable string)
            last_avatar_part = avatar_overlay_parts[-1]
            # Extract the [avX:v] part and add positioning
            # We need to overlay all avatar parts and position them
            # Simplified: take the first avatar clip, add breathing + Ken Burns zoom, position bottom-center

            # Get S, R, P from avatar config
            z = f"(1+{avatar_mod.BREATH}*sin(2*PI*t/{avatar_mod.BREATH_PERIOD}))"  # breathing

            # Ken Burns: slight zoom from 0.98 to 1.02 over the video
            kb = f"(1+0.02*(t/{total:.3f}))"  # slow zoom

            # Position at bottom-center
            y_pos = f"'{av['cy']:.1f}-h/2'"  # bottom center y

            # Combine all avatar overlay parts with alpha merge
            if len(avatar_overlay_parts) == 1:
                # Single avatar overlay
                f.append(f"[{avatar_overlay_parts[0]}]scale=w='trunc({P}*{kb}/2)*2':h='trunc({P}*{kb}/2)*2':eval=frame")
                f.append(f"[v0]overlay={R}:{R}:format=rgb:shortest=1,format=rgba")
                f.append(f"[v0]overlay={R}:{R}:format=rgb:shortest=1")
            else:
                # Multiple avatar parts - merge them
                # For simplicity, use the first one with enable
                f.append(f"[{avatar_overlay_parts[0]}]")
                for av_part in avatar_overlay_parts[1:]:
                    f.append(f"[{av_part}]")
                # Alpha merge all avatar layers
                f.append(f"[{avatar_overlay_parts[0].split('[')[1].split(']:')[0]}][{''.join([a.split('[')[1].split(']:')[0] for a in avatar_overlay_parts[1:]])}]alphamerge[avc]")
                f.append(f"[avc]scale=w='trunc({P}*{kb}/2)*2':h='trunc({P}*{kb}/2)*2':eval=frame")

            # overlay at bottom-center
            overlay("avf", 0, total, x=f"'{av['cx']:.1f}-w/2'", y=y_pos)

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
    vi = add("-i", str(voice))
    if music and Path(music).exists():
        mi = add("-stream_loop", "-1", "-i", str(music))
        lufs = float(v.get("music_lufs", -28))
        f.append(f"[{mi}:a]atrim=0:{total + 1:.3f},aformat=channel_layouts=stereo,lowpass=f=4200,"
                 f"loudnorm=I={lufs}:LRA=7:TP=-9,aresample=48000,"
                 f"afade=t=in:d=1.0,afade=t=out:st={max(0, total - 1.5):.3f}:d=1.5[mu]")
        f.append(f"[{vi}:a][mu]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]")
        amap = "[aout]"
    else:
        amap = f"{vi}:a"

    cmd = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(f),
           "-map", "[vout]", "-map", amap, "-t", f"{total:.3f}",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", str(v["crf"]), "-pix_fmt", "yuv420p",
           "-r", str(fps), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    log.info("rendering %s (%.1fs, %d sections, %d b-roll, music: %s, avatar: %s)",
             out.name, total, len(spans), len(broll),
             f"{v.get('music_lufs', -28)} LUMS" if music else "no", "yes" if (av and avatar) else "no")
    t_start = time.monotonic()
    run(cmd)
    log.info("ffmpeg render took %.1fs", time.monotonic() - t_start)