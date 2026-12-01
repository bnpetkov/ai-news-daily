#!/usr/bin/env python3
"""Migrate old output/ structure to new episodes/ structure.

Old: output/YYYY-MM-DD/ (flat)
New: episodes/ai/YYYY-MM-DD/{sources,script,audio,visuals,subtitles,final,meta.json}
"""
import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD_OUTPUT = ROOT.parent / "output"
NEW_EPISODES = ROOT / "episodes" / "ai"


def migrate_episode(old_dir: Path, theme: str = "ai"):
    """Migrate one episode directory."""
    date_str = old_dir.name
    # Skip test directories
    if "-v" in date_str or "avatar" in date_str or "test" in date_str or "sante" == date_str:
        print(f"  Skipping {date_str} (test/variant)")
        return

    new_dir = NEW_EPISODES / date_str
    new_dir.mkdir(parents=True, exist_ok=True)

    # Create subdirectories
    for sub in ["sources", "script", "audio", "visuals", "visuals/cards", "visuals/broll", "visuals/key_figures", "subtitles", "final"]:
        (new_dir / sub).mkdir(parents=True, exist_ok=True)

    # Map old files to new locations
    mappings = {
        # Sources
        "candidates.json": "sources/candidates.json",
        # Script
        "script.json": "script/script_fr.json",
        "publish.txt": "script/publish.txt",
        # Audio - voice.wav is in _work/
        # Visuals
        "thumbnail.png": "visuals/thumbnail.png",
        "timeline.json": "visuals/timeline.json",
        # Subtitles
        "subtitles_fr.srt": "subtitles/subtitles_fr.srt",
        "subtitles_en.srt": "subtitles/subtitles_en.srt",
        # Final
        "video.mp4": "final/video.mp4",
    }

    for old_name, new_rel in mappings.items():
        old_file = old_dir / old_name
        if old_file.exists():
            new_file = new_dir / new_rel
            new_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(old_file, new_file)
            print(f"  ✔ {old_name} → {new_rel}")
        else:
            print(f"  ⊘ {old_name} (not found)")

    # Copy _work/voice.wav if exists
    work_voice = old_dir / "_work" / "voice.wav"
    if work_voice.exists():
        shutil.copy2(work_voice, new_dir / "audio" / "voice.wav")
        print(f"  ✔ _work/voice.wav → audio/voice.wav")

    # Copy _work/cards/ if exists
    work_cards = old_dir / "_work"
    if work_cards.exists():
        for card in work_cards.glob("card_*.png"):
            shutil.copy2(card, new_dir / "visuals" / "cards" / card.name)
            print(f"  ✔ {card.name} → visuals/cards/")
        for clip in work_cards.glob("clips/*.wav"):
            shutil.copy2(clip, new_dir / "audio" / clip.name)
            print(f"  ✔ clips/{clip.name} → audio/")

    # Create meta.json from script.json + publish.txt
    script_file = old_dir / "script.json"
    publish_file = old_dir / "publish.txt"

    meta = {
        "title": "",
        "description": "",
        "tags": ["#IA", "#AI"],
        "status": "published" if (old_dir / "video.mp4.published").exists() else "draft",
        "date": date_str,
        "theme": theme
    }

    if script_file.exists():
        script = json.loads(script_file.read_text(encoding="utf-8"))
        meta["title"] = script.get("title_fr", "")
        meta["description"] = script.get("description", "")
        meta["tags"] = script.get("hashtags", ["#IA", "#AI"])

    if publish_file.exists():
        # publish.txt has description + sources
        pass

    meta_file = new_dir / "meta.json"
    meta_file.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  ✔ meta.json created")

    print(f"✔ Migrated {date_str}")


def main():
    print("Migrating old episodes...")

    # Main AI theme
    for old_dir in sorted(OLD_OUTPUT.iterdir()):
        if old_dir.is_dir() and old_dir.name.startswith("2026-"):
            migrate_episode(old_dir, "ai")

    # Santé theme
    sante_dir = OLD_OUTPUT / "sante"
    if sante_dir.exists():
        for old_dir in sorted(sante_dir.iterdir()):
            if old_dir.is_dir() and old_dir.name.startswith("2026-"):
                migrate_episode(old_dir, "sante")

    print("\n✔ Migration complete!")
    print(f"New structure at: {NEW_EPISODES}")
    print(f"Santé at: {ROOT / 'episodes' / 'sante'}")


if __name__ == "__main__":
    main()