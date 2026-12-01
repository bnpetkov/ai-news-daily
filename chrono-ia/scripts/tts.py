"""Step 3 — French voice-over, one clip per sentence, with word-level timestamps.

edge-tts gives WordBoundary events → exact karaoke timing for every on-screen word.
The pronunciation dictionary (src/pronounce.py) only changes what is spoken; word timings are
mapped back to the original on-screen words. Piper (offline fallback) has no word events →
timings are estimated from word length.
"""
import asyncio
import sys
import time
import wave
from pathlib import Path

import numpy as np

from . import pronounce
from .util import ROOT, duration, log, run

RATE = 24000  # Hz, mono 16-bit
SILENCE = 10 ** (-50 / 20) * 32768  # -50 dBFS, same threshold as before


def _edge(text: str, out_mp3: Path, cfg: dict) -> list[tuple[str, float, float]]:
    """Synthesise with edge-tts. Returns word boundaries [(text, start_s, end_s)] relative to audio start."""
    import edge_tts
    voices = cfg.get("edge_voices") or [cfg.get("edge_voice", "fr-FR-HenriNeural")]
    if cfg.get("_edge_ok"):  # once a voice worked, stick with it for the whole video
        voices = [cfg["_edge_ok"]]

    async def synth(voice):
        comm = edge_tts.Communicate(text, voice, rate=cfg.get("edge_rate", "+0%"), boundary="WordBoundary")
        audio, words = bytearray(), []
        async for ch in comm.stream():
            if ch["type"] == "audio":
                audio += ch["data"]
            elif ch["type"] == "WordBoundary":
                # Use the full boundary text for better alignment
                words.append((ch["text"], ch["offset"] / 1e7, (ch["offset"] + ch["duration"]) / 1e7))
        return bytes(audio), words

    last = None
    for voice in [v for v in voices for _ in range(2)]:  # each voice gets 2 tries (network hiccups)
        try:
            audio, words = asyncio.run(synth(voice))
            if len(audio) > 1000:
                out_mp3.write_bytes(audio)
                cfg["_edge_ok"] = voice
                return words
            last = "no audio"
        except Exception as e:
            last = e
            time.sleep(1)
    raise RuntimeError(f"edge-tts failed: {last}")


def _piper(text: str, out_wav: Path, cfg: dict) -> list:
    model = ROOT / cfg["piper_model"]
    if not model.exists():
        raise RuntimeError(f"piper model missing: {model} (see README)")
    run([sys.executable, "-m", "piper", "-m", str(model), "-f", str(out_wav),
         "--length-scale", str(cfg.get("piper_length_scale", 1.0))], input=text)
    return []


def _to_wav(src: Path, dst: Path) -> float:
    """Decode to mono 24 kHz and trim leading/trailing silence (pauses are controlled by us).
    Returns the seconds trimmed at the start, so word timestamps can be shifted to match."""
    run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-ac", "1", "-ar", str(RATE),
         "-sample_fmt", "s16", str(dst)])
    with wave.open(str(dst)) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    loud = np.flatnonzero(np.abs(pcm.astype(np.int32)) > SILENCE)
    if not len(loud):
        return 0.0
    a, b = int(loud[0]), int(loud[-1]) + 1
    with wave.open(str(dst), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes(pcm[a:b].tobytes())
    return a / RATE


def _norm(s: str) -> str:
    return "".join(c for c in s.lower() if c.isalnum())


def estimate_words(words: list[str], start: float, end: float) -> list[dict]:
    """Spread words over [start, end] proportionally to their length (no real timings available)."""
    weights = [len(w) + 2 for w in words]
    tot, t, out = sum(weights) or 1, start, []
    for w, wt in zip(words, weights):
        d = (end - start) * wt / tot
        out.append({"w": w, "start": t, "end": t + d})
        t += d
    return out


def align_words(shown: list[str], spoken: list[str], bounds: list[tuple[str, float, float]],
                dur: float) -> list[dict]:
    """Map edge-tts boundaries (spoken text) back to on-screen words.

    Both sides are flattened to alphanumeric characters; each boundary's duration is spread over
    its characters, so a display word gets the time of the characters it was spoken as — robust
    to splits ("l'I" + "A") and merges ("1 minute") the TTS engine makes.
    """
    cs, ce = [], []
    for text, a, b in bounds:
        n = len(_norm(text))
        for k in range(n):
            cs.append(a + (b - a) * k / n)
            ce.append(a + (b - a) * (k + 1) / n)
    targets = [_norm(s) for s in spoken]
    total = sum(len(t) for t in targets)
    if not cs or not total:
        return estimate_words(shown, 0.0, dur)
    if len(cs) != total:
        log.debug("word alignment: %d spoken chars vs %d boundary chars (proportional)", total, len(cs))
    scale = len(cs) / total
    out, pos = [], 0
    for w, t in zip(shown, targets):
        if not t:  # pure punctuation ("—", "!") → glue to the previous word
            if out:
                out[-1]["w"] += " " + w
            else:
                out.append({"w": w, "start": cs[0], "end": cs[0]})
            continue
        c0 = min(len(cs) - 1, int(round(pos * scale)))
        c1 = max(c0 + 1, min(len(cs), int(round((pos + len(t)) * scale))))
        out.append({"w": w, "start": cs[c0], "end": ce[c1 - 1]})
        pos += len(t)
    return out


def synth_sentence(text: str, dst: Path, cfg: dict) -> tuple[str, list[dict]]:
    """Synthesise one sentence. Returns (engine, words) — word times relative to the trimmed clip."""
    spoken, shown, spoken_words = pronounce.speak(text) if cfg.get("pronunciation", True) \
        else (text, text.split(), text.split())
    engines = [cfg["engine"]] + ([cfg["fallback"]] if cfg.get("fallback") and cfg["fallback"] != cfg["engine"] else [])
    last = None
    for eng in engines:
        if eng == "edge" and cfg.get("_edge_dead"):
            continue
        try:
            raw = dst.with_suffix(".raw.mp3" if eng == "edge" else ".raw.wav")
            bounds = (_edge if eng == "edge" else _piper)(spoken, raw, cfg)
            lead = _to_wav(raw, dst)
            raw.unlink(missing_ok=True)
            with wave.open(str(dst)) as w:
                dur = w.getnframes() / RATE
            bounds = [(t, max(0.0, a - lead), min(dur, b - lead)) for t, a, b in bounds]
            words = align_words(shown, spoken_words, bounds, dur) if bounds else estimate_words(shown, 0.0, dur)
            return eng, words
        except Exception as e:
            last = e
            log.warning("tts engine %s failed: %s", eng, str(e)[:300])
            if eng == "edge":
                cfg["_edge_dead"] = True  # don't keep retrying for every sentence
    raise RuntimeError(f"all TTS engines failed: {last}")


def build_voiceover(script: dict, workdir: Path, cfg: dict) -> tuple[Path, list[dict], float]:
    """Returns (voice.wav, timeline, total_seconds).

    timeline = [{"section": "hook"|"story1".."storyN"|"outro", "fr": str, "en": str,
                 "start": float, "end": float, "words": [{"w", "start", "end"}, ...]}, ...]
    """
    tcfg = cfg["tts"]
    clips = workdir / "clips"
    clips.mkdir(parents=True, exist_ok=True)

    # English is optional (subtitles.language: fr) → "" when the script has no translation
    sections = [("hook", [(script["hook_fr"], script.get("hook_en", ""))])]
    for i, s in enumerate(script["stories"], 1):
        en = s.get("sentences_en") or []
        if len(en) != len(s["sentences_fr"]):  # never drop a French sentence because of the translation
            en = [""] * len(s["sentences_fr"])
        sections.append((f"story{i}", list(zip(s["sentences_fr"], en))))
    sections.append(("outro", [(script["outro_fr"], script.get("outro_en", ""))]))

    timeline, frames, t = [], [], 0.25
    frames.append(b"\x00\x00" * int(RATE * 0.25))
    used = set()
    k = 0
    for si, (name, sents) in enumerate(sections):
        if si > 0:
            pad = tcfg["pause_section"]
            frames.append(b"\x00\x00" * int(RATE * pad))
            t += pad
        for j, (fr, en) in enumerate(sents):
            if j > 0:
                pad = tcfg["pause_sentence"]
                frames.append(b"\x00\x00" * int(RATE * pad))
                t += pad
            k += 1
            wav = clips / f"{k:02d}.wav"
            eng, words = synth_sentence(fr, wav, tcfg)
            used.add(eng)
            with wave.open(str(wav)) as w:
                data = w.readframes(w.getnframes())
            d = len(data) / 2 / RATE
            frames.append(data)
            words = [{**w, "start": t + w["start"], "end": t + w["end"]} for w in words]
            timeline.append({"section": name, "fr": fr, "en": en, "start": t, "end": t + d,
                             "words": words, "timing": "edge" if eng == "edge" else "estimated"})
            t += d
    frames.append(b"\x00\x00" * int(RATE * 0.6))
    t += 0.6

    raw = workdir / "voice_raw.wav"
    with wave.open(str(raw), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes(b"".join(frames))

    speed = 1.0
    if t > tcfg["max_duration"]:
        speed = t / tcfg["max_duration"]
        if speed > tcfg["max_speedup"]:
            raise TooLong(t)
        log.info("voice %.1fs > %.1fs → speeding up ×%.3f", t, tcfg["max_duration"], speed)
        for seg in timeline:
            seg["start"] /= speed; seg["end"] /= speed
            for w in seg["words"]:
                w["start"] /= speed; w["end"] /= speed
        t /= speed

    out = workdir / "voice.wav"
    run(["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-af",
         f"atempo={speed:.4f},loudnorm=I=-14:TP=-1.5:LRA=11",
         "-ar", "48000", "-ac", "2", str(out)])
    raw.unlink(missing_ok=True)
    log.info("voice-over %.1fs with %s", t, "+".join(sorted(used)))
    return out, timeline, max(t, duration(out))


class TooLong(Exception):
    def __init__(self, seconds):
        super().__init__(f"voice-over too long: {seconds:.1f}s")
        self.seconds = seconds
