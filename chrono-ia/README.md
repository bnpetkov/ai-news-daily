# Chrono-IA

Daily 1-minute AI news videos (French voice, English subtitles, static avatar presenter).

**Themes:**
- `ai` — "IA EN 1 MINUTE" (tech/AI news)
- `sante` — "SANTÉ EN 1 MINUTE" (health/medical news)

---

## Structure

```
chrono-ia/
├── brand/                    # Brand assets (in git)
│   ├── chrono-ia-800.png     # Logo
│   ├── colors.yaml           # Color palette
│   ├── font/SpaceGrotesk-Bold.ttf
│   ├── intro.mp4 / outro.mp4 (optional)
│   └── music/                # Royalty-free tracks (not in git)
├── avatar/                   # Presenter assets (in git)
│   └── presenter.png         # Static avatar (circle cutout)
├── episodes/                 # NOT IN GIT (large files)
│   ├── ai/                   # AI theme episodes
│   │   └── YYYY-MM-DD/
│   │       ├── sources/      # Raw articles (candidates.json)
│   │       ├── script/       # script_fr.json, publish.txt
│   │       ├── audio/        # voice.wav
│   │       ├── visuals/      # Cards, b-roll, key figures
│   │       │   ├── cards/    # Title/story/outro cards
│   │       │   ├── broll/    # Pexels/Kling clips
│   │       │   └── key_figures/
│   │       ├── subtitles/    # subtitles_fr.srt, subtitles_en.srt
│   │       ├── final/        # video.mp4 (1080×1920)
│   │       └── meta.json     # Title, description, tags, status
│   └── sante/                # Santé theme (same structure)
├── templates/                # Prompt templates (in git)
├── scripts/                  # Pipeline scripts (in git)
│   ├── new_episode.sh        # Create today's episode folder
│   ├── fetch_news.py         # RSS + Firecrawl
│   ├── generate_script.py    # LLM script writing
│   ├── generate_audio.py     # TTS (edge-tts / Piper)
│   ├── generate_visuals.py   # Cards, key figures, particles
│   ├── render_video.py       # FFmpeg assembly
│   ├── publish_video.py      # → videotheque + Windows
│   ├── sync_windows_downloads.ps1  # Windows scheduled task
│   └── migrate_old_episodes.py # One-time migration
├── config/                   # Configuration (in git)
│   ├── config.yaml           # AI theme
│   ├── config_sante.yaml     # Santé theme
│   ├── pronunciation_fr.yaml # TTS pronunciation rules
│   └── .env.example          # Secrets template
├── logs/
└── .gitignore
```

---

## Pipeline (Step by Step)

### 1. Create Episode Folder
```bash
./scripts/new_episode.sh ai          # for AI theme
./scripts/new_episode.sh sante       # for Santé theme
```
Creates `episodes/ai/YYYY-MM-DD/` with all subfolders and empty `meta.json`.

### 2. Fetch News (`fetch_news.py`)
- RSS feeds from config
- Optional: Firecrawl for full article text
- Saves `episodes/ai/YYYY-MM-DD/sources/candidates.json`

### 3. Generate Script (`generate_script.py`)
- LLM (Claude CLI / Anthropic API / Ollama)
- French script + English translation
- Saves `episodes/ai/YYYY-MM-DD/script/script_fr.json`

### 4. Generate Audio (`generate_audio.py`)
- edge-tts (Microsoft neural voices, default)
- Fallback: Piper (local, offline)
- Word-level timestamps for karaoke subtitles
- Saves `episodes/ai/YYYY-MM-DD/audio/voice.wav`

### 5. Generate Visuals (`generate_visuals.py`)
- Title/story/outro cards (Pillow)
- Animated key figures (counting up)
- Drifting particles background
- Avatar assets (circle cutout + glow ring)
- Saves to `episodes/ai/YYYY-MM-DD/visuals/`

### 6. Render Video (`render_video.py`)
- FFmpeg filter complex:
  - Animated gradient background
  - B-roll (optional, darkened)
  - Particles
  - Title cards (cross-fade + slide)
  - Key figures (count up, move with card)
  - Light sweep at scene changes
  - Avatar presenter (breathing zoom, hook→story glide)
  - Progress bar
  - Karaoke subtitles (ASS)
- Audio: voice (-14 LUFS) + music bed (configurable LUFS)
- Output: `episodes/ai/YYYY-MM-DD/final/video.mp4` (1080×1920, 30fps)

### 7. Publish (`publish_video.py`)
1. **Videotheque** (Linux server): calls `~/videotheque/publier.py` → `/srv/videos/ia-en-1-minute/`
2. **Windows Downloads**: `scp` to Windows PC via SSH key

---

## Configuration

### Main Config: `config/config.yaml` (AI theme)
```yaml
theme: ai
news:
  feeds: [...]
  keywords: [...]
llm:
  backend: claude_cli        # claude_cli | anthropic_api | ollama
tts:
  engine: edge               # edge | piper
video:
  width: 1080
  height: 1920
  colors: {...}
avatar:
  enabled: true
  file: avatar/presenter.png
  size: 420
subtitles:
  language: en               # en | fr
```

### Santé Config: `config/config_sante.yaml`
Same structure, different feeds/colors/brand.

### Secrets: `.env` (NOT in git)
```bash
ANTHROPIC_API_KEY=...        # if llm.backend: anthropic_api
PEXELS_API_KEY=...           # for B-roll stock videos
FIRECRAWL_API_KEY=...        # for full article extraction
```

---

## Setup (Linux Server)

```bash
# 1. Clone repo
git clone https://github.com/bnpetkov/ai-news-daily.git chrono-ia
cd chrono-ia

# 2. Install system deps
sudo apt-get update && sudo apt-get install -y ffmpeg python3-venv python3-pip fonts-inter

# 3. Python venv
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 4. French voice (Piper fallback)
V=assets/voices
B=https://huggingface.co/rhasspy/piper-voices/resolve/main/fr/fr_FR/siwis/medium
curl -sSL -o $V/fr_FR-siwis-medium.onnx $B/fr_FR-siwis-medium.onnx
curl -sSL -o $V/fr_FR-siwis-medium.onnx.json $B/fr_FR-siwis-medium.onnx.json

# 5. Brand font
cd brand/font
curl -sSL -o SpaceGrotesk-Bold.ttf "https://github.com/google/fonts/raw/main/ofl/spacegrotesk/SpaceGrotesk%5Bwght%5D.ttf"

# 6. Avatar
# Place presenter.png in avatar/ (or presenter.mp4 for looping video)

# 7. Secrets
cp .env.example .env
# Edit .env with your keys

# 8. Test
.venv/bin/python scripts/fetch_news.py --config config/config.yaml
```

---

## Windows Sync Setup

See `scripts/WINDOWS_SETUP.md` for step-by-step:

1. Generate SSH key on Windows: `ssh-keygen -t ed25519`
2. Copy public key to Linux `~/.ssh/authorized_keys`
3. Create SSH config alias (`linux-server`)
4. Test: `ssh linux-server "ls /srv/videos/ia-en-1-minute/"`
5. Run sync script manually: `.\sync_windows_downloads.ps1 -ServerAlias linux-server -LocalDir "~\Downloads\chrono-ia"`
6. Create **Task Scheduler** task to run hourly/daily

---

## Daily Run (Automated)

Systemd timer (installed by `deploy/install.sh`):
- Runs at 05:30 daily
- Executes: `run_daily.py --config config.yaml` (or `config_sante.yaml`)

Manual run:
```bash
cd chrono-ia
.venv/bin/python run_daily.py --config config/config.yaml --force
```

---

## Kling AI Video Generation (Manual Approval Required)

**Rule:** Never generate with Kling without explicit approval.

When you want Kling B-roll:
1. Script shows: model, duration, cost in credits
2. You confirm: "yes"
3. Script generates and downloads clips
4. Clips saved to `episodes/ai/YYYY-MM-DD/visuals/broll/`

---

## Migration from Old Structure

Old: `output/YYYY-MM-DD/` (flat)
New: `episodes/ai/YYYY-MM-DD/` (structured)

Run once:
```bash
python scripts/migrate_old_episodes.py
```

Preserves: `script.json`, `candidates.json`, `video.mp4`, `subtitles`, `thumbnail`, `timeline`, `voice.wav`, cards.

---

## Requirements

- Python 3.10+
- FFmpeg 5+
- `edge-tts` (pip) — primary TTS
- `piper-tts` (pip) — fallback TTS
- `Pillow`, `numpy`, `pyyaml` (pip)
- `claude` CLI (for `claude_cli` backend) OR `ANTHROPIC_API_KEY`

---

## License

MIT — use freely for your own news channel.