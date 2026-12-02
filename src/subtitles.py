"""Step 4 — subtitles.

`subtitles.language` in config.yaml (default "en"):
  fr → burned-in French karaoke built from the exact words the voice speaks (hook_fr / sentences_fr /
       outro_fr, edge-tts word timings) + subtitles_fr.srt. No English translation needed.
  en → burned-in English karaoke (estimated timing) + subtitles_fr.srt and subtitles_en.srt.
"""
from pathlib import Path

from .tts import estimate_words
from .util import subtitle_lang


def srt_languages(cfg: dict) -> list[str]:
    """Which subtitles_<lang>.srt files to write. French always exists (it is what the voice says)."""
    return ["fr"] if subtitle_lang(cfg) == "fr" else ["fr", "en"]


def _ass_color(hex_color: str) -> str:
    h = hex_color.lstrip("#").removeprefix("0x").upper()
    return f"&H{h[4:6]}{h[2:4]}{h[0:2]}&"


def _group(words: list[dict], max_chars: int, max_lines: int) -> list[list[list[dict]]]:
    """Greedy: words → lines (≤ max_chars) → cues (≤ max_lines). Returns cues of lines of words."""
    cues, lines, cur = [], [], []
    for w in words:
        test = " ".join(x["w"] for x in cur + [w])
        if cur and len(test) > max_chars:
            lines.append(cur)
            cur = []
            if len(lines) == max_lines:
                cues.append(lines)
                lines = []
        cur.append(w)
    if cur:
        lines.append(cur)
    if lines:
        cues.append(lines)
    # avoid a lonely 1–2 word cue at the end of a sentence: rebalance with the previous cue
    if len(cues) > 1 and sum(len(l) for l in cues[-1]) <= 2 and len(cues[-2]) == max_lines:
        cues[-1].insert(0, cues[-2].pop())
    return cues


def build_cues(timeline: list[dict], cfg: dict, lang: str = "fr") -> list[dict]:
    """cues = [{"start", "end", "lines": [[{"w","start","end"}, ...], ...]}]"""
    scfg = cfg["subtitles"]
    cues = []
    for seg in timeline:
        if lang == "fr" and seg.get("words"):
            words = seg["words"]
        else:
            words = estimate_words(seg[lang].split(), seg["start"], seg["end"])
        for lines in _group(words, scfg["max_chars_line"], scfg["max_lines"]):
            cues.append({"start": lines[0][0]["start"], "end": lines[-1][-1]["end"], "lines": lines})
    # hold each cue a little after its last word, and bridge tiny gaps so subtitles don't flicker
    for a, b in zip(cues, cues[1:]):
        gap = b["start"] - a["end"]
        a["end"] = b["start"] if gap < 0.35 else a["end"] + 0.25
    if cues:
        cues[-1]["end"] += 0.4
    return cues


def _srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def _ass_time(t: float) -> str:
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def write_srt(cues, path: Path):
    out = []
    for i, c in enumerate(cues, 1):
        text = "\n".join(" ".join(w["w"] for w in line) for line in c["lines"])
        out += [str(i), f"{_srt_time(c['start'])} --> {_srt_time(c['end'])}", text, ""]
    path.write_text("\n".join(out), encoding="utf-8")


def write_ass(cues, path: Path, cfg: dict, hook_end: float = 0.0, key=None):
    """Karaoke: one ASS event per spoken word. Already-spoken words are white, the current word is
    highlighted in the accent colour, upcoming words are dimmed (subtitles.upcoming_color).
    With the avatar (cfg["_avatar"]) the subtitles sit just above it; during the hook (t < hook_end)
    they keep the normal position, under the big centred avatar.
    key(word, previous_word) → True: the word is shown in brand red (accent) once spoken."""
    v, s = cfg["video"], cfg["subtitles"]
    av = cfg.get("_avatar")
    margin = av["sub_margin_v"] if av else s["margin_v"]
    hook_margin = av["hook_sub_margin_v"] if av else s["margin_v"]
    hi, dim = _ass_color(v["colors"]["accent2"]), _ass_color(s.get("upcoming_color", "#8c93b8"))
    kc = _ass_color(v["colors"]["accent"])
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {v['width']}
PlayResY: {v['height']}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{s['font']},{s['size']},&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,5,3,2,70,70,{margin},1
Style: SubHook,{s['font']},{s['size']},&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,5,3,2,70,70,{hook_margin},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    for c in cues:
        style = "SubHook" if c["start"] < hook_end else "Sub"
        flat = [w for line in c["lines"] for w in line]
        for i, w in enumerate(flat):
            a = c["start"] if i == 0 else w["start"]
            b = flat[i + 1]["start"] if i + 1 < len(flat) else c["end"]
            if b - a < 0.01:
                continue
            parts, k, prev = [], 0, ""
            for li, line in enumerate(c["lines"]):
                toks = []
                for x in line:
                    txt = x["w"].replace("{", "(").replace("}", ")")
                    spoken = kc if key and key(x["w"], prev) else ("&HFFFFFF&" if key else hi)
                    prev = x["w"]
                    if k < i:
                        toks.append(f"{{\\1c{spoken if key else '&HFFFFFF&'}}}{txt}")
                    elif k == i:
                        pop = r"\fscx120\fscy120\t(0,110,\fscx100\fscy100)" if s.get("pop") else ""
                        toks.append(f"{{\\1c{spoken}{pop}}}{txt}")
                    else:
                        toks.append(f"{{\\1c{dim}}}{txt}")
                    k += 1
                parts.append(" ".join(toks))
            fx = r"{\fad(90,0)}" if i == 0 else ""
            text = "\\N".join(parts)
            events.append(f"Dialogue: 0,{_ass_time(a)},{_ass_time(b)},{style},,0,0,0,,{fx}{text}")
    path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
