#!/usr/bin/env python3
"""Publish finished video to videotheque and Windows Downloads.

Usage: python publish_video.py <theme> <video.mp4> [title]
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VIDEO_ROOT = Path("/srv/videos")
PUBLIER = Path.home() / "videotheque" / "publier.py"


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    theme, video_path = sys.argv[1], Path(sys.argv[2])
    title = sys.argv[3] if len(sys.argv) > 3 else None

    if not video_path.is_file():
        print(f"Video not found: {video_path}")
        return 1

    # 1. Publish to videotheque (Linux server)
    if PUBLIER.exists():
        cmd = ["python3", str(PUBLIER), theme, str(video_path)]
        if title:
            cmd.append(title)
        subprocess.run(cmd, check=True)
    else:
        print(f"⚠️ publier.py not found at {PUBLIER}")

    # 2. Copy to Windows Downloads via scp
    # Requires: SSH key set up, Windows host in ~/.ssh/config
    win_host = "windows-pc"  # alias in ~/.ssh/config
    win_dest = "~/Downloads/chrono-ia"
    try:
        subprocess.run(["ssh", win_host, f"mkdir -p {win_dest}"], check=True)
        subprocess.run(["scp", str(video_path), f"{win_host}:{win_dest}/"], check=True)
        print(f"✔ Copied to {win_host}:{win_dest}")
    except subprocess.CalledProcessError as e:
        print(f"⚠️ Windows copy failed (is SSH key set up?): {e}")

    return 0


if __name__ == "__main__":
    sys.exit(main())