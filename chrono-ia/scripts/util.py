import json
import logging
import os
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("chrono-ia")

FR_DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
FR_MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
             "août", "septembre", "octobre", "novembre", "décembre"]


def load_config(path: Path | None = None) -> dict:
    with open(path or ROOT / "config" / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


DEFAULT_CONFIG = ROOT / "config" / "config.yaml"


def resolve_config(path: Path | None) -> Path:
    """--config value → absolute path (relative to the current dir, else to the project root)."""
    if path is None:
        return DEFAULT_CONFIG
    if not path.is_absolute() and not path.exists() and (ROOT / path).exists():
        path = ROOT / path
    return path.resolve()


def setup_paths(cfg: dict, config_path: Path) -> dict:
    """Where this config writes its files. Stored in cfg["_paths"].

    config.yaml           → episodes/ai/<day>/,         data/history.json,         logs/<day>.log
    any other config file → episodes/sante/<day>/, data/history-sante.json, logs/<theme>-<day>.log
    """
    theme = str(cfg.get("theme") or "").strip()
    if not theme or theme == "ai":
        paths = {
            "output": ROOT / "episodes" / "ai",
            "history": ROOT / "data" / "history.json",
            "log_prefix": ""
        }
    else:
        if not all(c.isalnum() or c in "-_" for c in theme):
            raise ValueError(f'{config_path}: needs a "theme" key (letters, digits, - or _), got {theme!r}')
        paths = {
            "output": ROOT / "episodes" / theme,
            "history": ROOT / "data" / f"history-{theme}.json",
            "log_prefix": f"{theme}-"
        }
    cfg["_paths"] = {**paths, "theme": theme or "ai", "config": config_path}
    return cfg["_paths"]


def fixed_outro(cfg: dict) -> tuple[str, str] | None:
    """The closing line spoken in every episode: video.cta_fr + optional video.outro_end_fr
    (e.g. "Parlez-en à votre médecin."). None when no cta_fr is configured."""
    v = cfg["video"]
    if not v.get("cta_fr"):
        return None
    join = lambda *p: " ".join(x.strip() for x in p if x and x.strip())
    return join(v["cta_fr"], v.get("outro_end_fr")), join(v.get("cta_en", ""), v.get("outro_end_en"))


def subtitle_lang(cfg: dict) -> str:
    """subtitles.language: "en" (default) or "fr".
    "fr" = subtitles use the exact French text the voice speaks, and no English translation is needed."""
    lang = (cfg.get("subtitles") or {}).get("language", "en")
    if lang not in ("fr", "en"):
        raise ValueError(f'subtitles.language must be "fr" or "en", got {lang!r}')
    return lang


def needs_en(cfg: dict) -> bool:
    return subtitle_lang(cfg) == "en"


def load_env():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def now(cfg) -> datetime:
    return datetime.now(ZoneInfo(cfg.get("timezone", "Europe/Zurich")))


def french_date(d: datetime) -> str:
    return f"{FR_DAYS[d.weekday()]} {d.day} {FR_MONTHS[d.month - 1]} {d.year}"


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    log.debug("run: %s", " ".join(map(str, cmd)))
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        raise RuntimeError(f"Command failed ({r.returncode}): {' '.join(map(str, cmd[:6]))} …\n{r.stderr[-2000:]}")
    return r


def duration(path: Path) -> float:
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    return float(r.stdout.strip())


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
