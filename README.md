# IA en 1 minute 🇫🇷🤖

Всеки ден автоматично едноминутно вертикално видео (1080×1920) с 3 новини за изкуствения интелект.
**Глас на френски, вградени караоке субтитри — на английски или на френски (`subtitles.language`; при `fr` всяка дума светва точно когато се изговаря).**

## Как работи

1. **`src/fetch.py`** събира новини от последните 36 ч. от RSS емисии и Hacker News (`config.yaml`), маха дублиращите се и вече използваните.
2. **`src/scriptgen.py`** подава новините на Claude (`claude -p`, т.е. Claude Code на сървъра). Той избира 3 и пише сценарий на френски (120–150 думи) + английски превод изречение по изречение (само при `subtitles.language: en`). Само факти от статиите, с проверка и до 3 опита.
3. **`src/tts.py`** прави френския глас изречение по изречение: Microsoft Edge глас, а ако няма интернет — локален Piper. Взима точното време на всяка дума (edge-tts `WordBoundary`). Преди синтеза **`src/pronounce.py`** прилага речника `pronunciation_fr.yaml` (напр. `IA` → `I.A.`, `LLM` → `L.L.M.`, `ChatGPT` → `Tchat G.P.T.`) — само за гласа, на екрана остава оригиналният правопис. Нормализира звука и ускорява леко, ако излиза над 59 сек.
4. **`src/subtitles.py`** — караоке субтитри (`.ass`, изговорената дума е в цвят `accent2`) на езика от `subtitles.language` + `subtitles_fr.srt` (и `subtitles_en.srt` при `en`) за качване
5. **`src/visuals.py`** — карти със заглавие, номер и източник, финален екран с постоянния призив, лента за прогрес и светлинен преход (без чужди снимки, без проблеми с авторски права)
6. **`src/render.py`** сглобява всичко с ffmpeg: анимиран градиентен фон, карти с плавни преходи (изплъзване + светлинна вълна), градиентна прогрес лента горе, вградени субтитри и тиха фонова музика на постоянни −28 LUFS (паузите никога не са в пълна тишина).

## Резултат за деня → `output/ГГГГ-ММ-ДД/`

| Файл | Какво е |
|---|---|
| `video.mp4` | готовото видео |
| `subtitles_fr.srt` / `subtitles_en.srt` | субтитрите отделно (за YouTube; `_en` само при `subtitles.language: en`) |
| `thumbnail.png` | миниатюра |
| `publish.txt` | заглавие, описание, хаштагове и линкове към източниците |
| `script.json` | сценарият |

## Инсталация на сървъра (Ubuntu)

```bash
git clone https://github.com/bnpetkov/ai-news-daily.git ~/ai-news-daily
cd ~/ai-news-daily
./deploy/install.sh
```

Скриптът инсталира ffmpeg, Python пакетите и офлайн френския глас. Пуска и таймер, който работи **всеки ден в 05:30** (дори когато никой не е логнат).

Тест веднага:
```bash
.venv/bin/python run_daily.py --force
```

## Команди

```bash
.venv/bin/python run_daily.py              # пълен цикъл за днес
.venv/bin/python run_daily.py --dry-run    # само новини + сценарий
.venv/bin/python run_daily.py --force      # прави днешното видео наново
.venv/bin/python run_daily.py --from-script output/2026-11-20/script.json   # рендер от готов/редактиран сценарий
.venv/bin/python run_daily.py --from-script output/2026-11-20/script.json --reuse-voice   # само нов рендер: същият глас (_work/voice.wav + timeline.json), без LLM и TTS
systemctl --user list-timers ia1minute.timer   # кога е следващото пускане
journalctl --user -u ia1minute -n 50           # лог от последното пускане
```

## Настройки (`config.yaml`)

- `news.feeds` — източниците (добавяй и махай свободно)
- `tts.edge_voices` — гласовете по ред на опитване (по подразбиране `fr-FR-RemyMultilingualNeural`, най-естественият мъжки; женски: `fr-FR-VivienneMultilingualNeural`)
- `video.handle` — името на канала в края на видеото
- `video.cta_fr` / `cta_en` — финалната фраза (глас + екран), еднаква във всички епизоди
- `video.transition` — продължителност на прехода между новините (сек.)
- `pronunciation_fr.yaml` — речник за произношение на гласа (добавяй свободно; `tts.pronunciation: false` го изключва)
- `subtitles.language` — `en` (по подразбиране: вградени английски субтитри с приблизителни времена + `subtitles_fr.srt` и `subtitles_en.srt`) или `fr` (вградени френски караоке субтитри дума по дума с гласа, само `subtitles_fr.srt`; сценарият е без английски превод)
- `video.colors` — цветовете
- `avatar` — аватар-водещ (без движение на устата): `enabled`, `file` (png/jpg се изрязва в кръг; `.mp4` се зацикля; по подразбиране `assets/avatar.png` — ако липсва, видеото е без аватар), `size` (420 px), `position` (`bottom-center`). На hook е по-голям и в центъра, после слиза долу; светещият пръстен пулсира според силата на гласа. Субтитрите се местят точно над аватара, а картите на новините стават малко по-компактни.
- `video.music` — `auto` = всеки ден се генерира оригинална фонова музика (без авторски права); `""` = без музика; или път до твой файл. `video.music_lufs` (−28) е силата ѝ — постоянна, под гласа (−14)
- **B-roll видеа:** вземи безплатен ключ от https://www.pexels.com/api/ и го сложи в `.env` като `PEXELS_API_KEY=...`. Тогава зад всяка новина ще има кратко стоково видео. Без ключ се ползва анимираният фон.
- `llm.backend` — `claude_cli` (по подразбиране) или `anthropic_api` (с ключ в `.env`)
- **Друга тема / канал:** копирай `config.yaml` (напр. `sante.yaml`), добави ключ `theme: sante` и пускай с `python run_daily.py --config sante.yaml`. Тогава файловете отиват в `output/sante/ГГГГ-ММ-ДД/`, `data/history-sante.json` и `logs/sante-ГГГГ-ММ-ДД.log`. Без `--config` (т.е. `config.yaml`) пътищата са както досега.
- `news.max_per_source` — най-много N кандидата от един източник (по подразбиране без ограничение)
- `llm.prompt_profile` — `ia` (по подразбиране) или `sante`: редакционните правила на сценария (`sante` = само изследвания/здравни власти, без медицински съвети, без сензационни думи)
- `video.hook_tagline` — текстът под името на първата карта, `{n}` = броят новини (по подразбиране `{n} actus IA à ne pas rater`)
- `video.outro_end_fr` / `outro_end_en` — по желание: изречение след `cta_fr`, изговаря се и се показва на финалната карта (в `sante.yaml`: „Parlez-en à votre médecin.“)

## Бележка за Claude Code на сървъра
Ако нещо не работи, кажи на Claude Code: *„Прочети README.md и логовете в `logs/` на ai-news-daily и оправи проблема“.*
