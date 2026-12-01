#!/usr/bin/env bash
# Chrono IA — тестова среда на сървъра с едно изпълнение.
#
#   bash chrono_setup.sh [PIXABAY_API_KEY]   (Pexels has paused new keys; an existing PEXELS_API_KEY in .env still works)
#
# Какво прави:
#   1. връща ~/ai-news-daily на клон main  → нощната автоматизация (старата верига) не се променя
#   2. вдига клон chrono-ia-wip в отделна папка ~/chrono-ia-test (git worktree)
#   3. инсталира Python пакетите и ffmpeg, ако липсват
#   4. слага ключа за Pexels (безплатен: https://www.pexels.com/api/) в ~/chrono-ia-test/.env
#   5. прави пробен епизод и показва къде е видеото
set -euo pipefail

MAIN="$HOME/ai-news-daily"
TEST="$HOME/chrono-ia-test"
BRANCH="chrono-ia-wip"
KEY="${1:-}"

say() { printf '\n▶ %s\n' "$*"; }

say "git: обновяване"
cd "$MAIN"
git fetch -q origin
if [ "$(git rev-parse --abbrev-ref HEAD)" != "main" ]; then
  if ! git checkout -q main; then
    echo "✖ Не мога да сменя на main (има незапазени промени). Виж: cd $MAIN && git status"
    exit 1
  fi
fi
git pull -q --ff-only origin main || true

say "тестова папка $TEST"
if [ -e "$TEST/.git" ]; then
  git -C "$TEST" checkout -q "$BRANCH" || true
else
  git worktree prune
  git worktree add -q "$TEST" "$BRANCH"
fi
git -C "$TEST" pull -q --ff-only origin "$BRANCH"

say "системни пакети"
for tool in ffmpeg ffprobe; do
  command -v "$tool" >/dev/null || { sudo apt-get update -qq && sudo apt-get install -y ffmpeg; break; }
done

say "python пакети (общата среда $MAIN/.venv)"
VENV="$MAIN/.venv"
[ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -r "$TEST/requirements.txt"

say "настройки"
if [ ! -e "$TEST/.env" ]; then
  if [ -f "$MAIN/.env" ]; then cp "$MAIN/.env" "$TEST/.env"; else : > "$TEST/.env"; fi
fi
if [ -n "$KEY" ]; then
  sed -i '/^PIXABAY_API_KEY=/d' "$TEST/.env"
  echo "PIXABAY_API_KEY=$KEY" >> "$TEST/.env"
fi
if grep -q '^\(PEXELS\|PIXABAY\)_API_KEY=.\+' "$TEST/.env"; then
  echo "  ключ за кадри: ✔"
else
  echo "  ⚠ Няма ключ за кадри → видеото ще е само с градиент, без клипове."
  echo "    Безплатен ключ (Pixabay): https://pixabay.com/api/docs/   После: bash $0 ТВОЯТ_КЛЮЧ"
fi

mkdir -p "$TEST/data" "$TEST/assets/voices" "$TEST/assets/broll"
for f in "$MAIN"/data/history*.json; do          # да не повтаря новини от последните дни
  [ -e "$f" ] || continue
  [ -e "$TEST/data/$(basename "$f")" ] || cp "$f" "$TEST/data/"
done
for f in "$MAIN"/assets/voices/*.onnx*; do       # резервният глас (Piper), ако го има
  [ -e "$f" ] || continue
  [ -e "$TEST/assets/voices/$(basename "$f")" ] || cp "$f" "$TEST/assets/voices/"
done

say "пробен епизод (на този лаптоп може да отнеме 10–20 минути)"
cd "$TEST"
"$VENV/bin/python" run_daily.py --force

VIDEO="$(ls -t "$TEST"/output/*/video.mp4 2>/dev/null | head -1 || true)"
if [ -z "$VIDEO" ]; then
  echo "✖ Видео не е произведено. Последните редове от дневника:"
  tail -n 25 "$(ls -t "$TEST"/logs/*.log | head -1)"
  exit 1
fi

say "готово"
ls -la "$VIDEO"
echo "Видеото е в: $VIDEO"
echo
echo "Към Windows (PowerShell на компютъра):"
echo "  scp bozhidar-petkov@192.168.1.103:$VIDEO \"\$env:USERPROFILE\\Downloads\\chrono-test.mp4\""
echo
echo "Видеотека — как се вика publier.py (прати ми този изход):"
python3 "$HOME/videotheque/publier.py" --help 2>&1 | head -20 || true
