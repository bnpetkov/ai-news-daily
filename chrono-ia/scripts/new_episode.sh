#!/usr/bin/env bash
set -e
# Usage: ./new_episode.sh <ai|sante>
THEME=${1:-ai}
DATE=$(date +%Y-%m-%d)
EP_DIR="episodes/$THEME/$DATE"

mkdir -p "chrono-ia/$EP_DIR"/{sources,script,audio,visuals/{cards,broll,key_figures},subtitles,final}
echo "{\"title\": \"\", \"description\": \"\", \"tags\": [], \"status\": \"draft\", \"synthetic_content\": true}" > "chrono-ia/$EP_DIR/meta.json"
echo "✔ Created $EP_DIR"
EOF
chmod +x /home/bozhidar-petkov/ai-news-daily/chrono-ia/scripts/new_episode.sh