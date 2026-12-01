"""French TTS pronunciation dictionary (spoken text only — subtitles keep the original spelling).

Works word by word so every on-screen word maps to exactly one spoken chunk; this is what lets
the karaoke subtitles line up edge-tts word timings with the original words.
"""
import re
from functools import lru_cache

import yaml

from .util import ROOT

DICT_FILE = ROOT / "config" / "pronunciation_fr.yaml"
ELISION = re.compile(r"^(?:[lLdDjJmMnNsStTcC]|[qQ]u|[jJ]usqu|[lL]orsqu|[pP]uisqu)['’]$")


@lru_cache(maxsize=1)
def _rules():
    data = yaml.safe_load(DICT_FILE.read_text(encoding="utf-8")) if DICT_FILE.exists() else {}
    rules = []
    for group, flags in (("case", 0), ("nocase", re.IGNORECASE)):
        for k, v in sorted((data.get(group) or {}).items(), key=lambda kv: -len(kv[0])):
            rules.append((re.compile(rf"(?<!\w){re.escape(k)}(?!\w)", flags), str(v)))
    return rules


def speak_word(word: str) -> str:
    """Spoken form of one on-screen word (punctuation and elisions preserved)."""
    out = word
    for rx, rep in _rules():
        def sub(m, rep=rep):
            before = m.string[:m.start()]
            # after an elision, a dotted acronym makes the voice pause ("l'I.A." → "l'I … A")
            # → hyphenated letters read smoothly: "l'I-A"
            if "." in rep and ELISION.search(before or "x"):
                return re.sub(r"\b(\w)\.(?=\w)", r"\1-", rep).rstrip(".")
            return rep
        out = rx.sub(sub, out)
    # a dotted acronym ending a sentence ("I.A..") → single dot
    return out.replace("..", ".")


def speak(text: str) -> tuple[str, list[str], list[str]]:
    """Returns (spoken_text, display_words, spoken_words) — the two word lists are index-aligned."""
    shown = text.split()
    spoken = [speak_word(w) for w in shown]
    return " ".join(spoken), shown, spoken
