"""Step 2 — pick the stories and write the French script (+ English translation when subtitles.language: en)."""
import json
import os
import re
import subprocess

import requests

from .util import fixed_outro, log, needs_en

PROMPT = """Tu es le rédacteur en chef de « Chrono IA », une vidéo verticale quotidienne
(TikTok / YouTube Shorts / Reels), faite en Suisse romande, qui résume en une minute chrono
les actualités de l'intelligence artificielle.
Date du jour : {date_fr}.

Voici les articles candidats (JSON). Ce sont tes SEULES sources :
{articles}

TÂCHE
1. Choisis les {n} actualités les plus intéressantes pour un large public francophone.
   Varie les sujets (ex. : nouveau modèle/produit, recherche, régulation/entreprise/société).
   Évite les promotions, les tutoriels et les articles d'opinion.
2. Écris le script de la voix off en français{en_task}.

RÈGLES DU SCRIPT
- Total de la voix off (hook + toutes les phrases + outro) : entre {wmin} et {wmax} mots en français.
- hook_fr : une seule phrase accrocheuse (≤ 12 mots).
- Pour chaque actualité : 2 ou 3 phrases courtes (≤ 16 mots chacune) : ce qui s'est passé, puis pourquoi c'est important.
- outro_fr : EXACTEMENT « {cta_fr} » (phrase fixe, identique chaque jour){en_outro}.
- Style oral, simple, dynamique. Explique tout terme technique en quelques mots.
- UNIQUEMENT des faits présents dans les articles fournis. N'invente aucun chiffre, date, nom ou citation.
  En cas de doute, omets le détail.
- Écris les nombres comme ils doivent être prononcés naturellement par une voix de synthèse.
  Garde l'orthographe normale des sigles et noms (IA, LLM, OpenAI, ChatGPT) : la prononciation est gérée automatiquement.
- headline_fr : titre à l'écran, 6 mots maximum.
{en_rule}- source : nom du média ; url : l'URL exacte de l'article utilisé.
- key_figure : LE chiffre clé de l'actualité s'il y en a un dans l'article (ex. {{"value": "83 $", "label": "prix de l'action"}},
  {{"value": "-40 %", "label": "de clics vers les sites"}}). value ≤ 14 caractères, label ≤ 30 caractères.
  Si l'article ne contient aucun chiffre marquant, mets null. N'invente jamais de chiffre.
- points_fr : 3 points-clés très courts pour l'écran (un par phrase, dans le même ordre), 44 caractères maximum chacun,
  sans point final (ex. ["3 nouveaux outils de bureau", "Humains et agents IA ensemble", "Cible Microsoft 365 et Google"]).
- broll_queries_en : 3 requêtes de 2 à 4 mots anglais pour une banque de vidéos libres (Pexels) : 3 plans DIFFÉRENTS,
  concrets et visuels qui illustrent l'actualité (sujet, lieu, geste, objet), en mouvement, lumineux, faciles à trouver
  (ex. ["data center servers", "hands typing laptop night", "city skyline timelapse"]).
  Pas de marque, pas de logo, pas de personne célèbre, pas de texte à l'écran.
- hook_broll_query_en : 2 à 4 mots anglais pour UN plan d'accroche spectaculaire (ex. "neon city night", "futuristic robot hand").
{extra}
Réponds UNIQUEMENT avec un objet JSON valide, sans texte autour, au format :
{{
  "title_fr": "titre de l'épisode",
  "hook_fr": "..."{en_hook},
  "hook_broll_query_en": "...",
  "stories": [
    {{"headline_fr": "...", "sentences_fr": ["...", "..."]{en_sent},
      "source": "...", "url": "https://...",
      "points_fr": ["...", "...", "..."],
      "key_figure": {{"value": "...", "label": "..."}} ou null, "broll_queries_en": ["...", "...", "..."]}}
  ],
  "outro_fr": "..."{en_out},
  "description": "description pour la publication (2-3 phrases en français)",
  "hashtags": ["#ChronoIA", "#IA", "#AI", "..."]
}}"""


PROMPT_SANTE = """Tu es le rédacteur en chef de « Santé en 1 minute », une vidéo verticale quotidienne
(TikTok / YouTube Shorts / Reels) qui résume les actualités santé et médecine pour le grand public.
Date du jour : {date_fr}.

Voici les articles candidats (JSON). Ce sont tes SEULES sources :
{articles}

TÂCHE
1. Choisis les {n} actualités les plus intéressantes pour un large public francophone.
   UNIQUEMENT des actualités issues de recherches scientifiques (études publiées), d'autorités de santé
   (OMS, ministères, agences sanitaires, Inserm, NIH, NHS…) ou de recommandations officielles.
   Exclus les faits divers, la politique hospitalière, les témoignages, les promotions et les articles d'opinion.
   Varie les sujets (ex. : alimentation, sommeil, cœur, cerveau, maladies, prévention, santé publique).
2. Écris le script de la voix off en français{en_task}.

RÈGLES DU SCRIPT
- Total de la voix off (hook + toutes les phrases + outro) : entre {wmin} et {wmax} mots en français.
- hook_fr : une seule phrase accrocheuse (≤ 12 mots), par exemple « Trois infos santé à connaître aujourd'hui ! ».
- Pour chaque actualité : 2 ou 3 phrases courtes (≤ 16 mots chacune) : ce qui a été trouvé ou décidé, puis pourquoi c'est important.
- outro_fr : EXACTEMENT « {cta_fr} » (phrase fixe, identique chaque jour){en_outro}.
- Style oral, simple, calme et précis. Explique tout terme médical en quelques mots.
- AUCUN conseil médical personnel : pas de dosage, pas de traitement à suivre, jamais « soignez-vous avec… »,
  « prenez… » ou « arrêtez… ». Tu informes, tu ne prescris pas.
- Indique toujours la nature et les limites de la preuve : « selon une étude », « chez la souris »,
  « étude préliminaire », « sur un petit groupe de patients »… quand c'est le cas.
  Ne présente jamais une corrélation comme une cause.
- AUCUN mot sensationnaliste : pas de « miracle », « révolutionnaire », « guérit », « incroyable », « choc ».
- UNIQUEMENT des faits présents dans les articles fournis. N'invente aucun chiffre, date, nom ou citation.
  En cas de doute, omets le détail.
- Écris les nombres comme ils doivent être prononcés naturellement par une voix de synthèse.
  Garde l'orthographe normale des sigles et noms (OMS, Inserm, NIH) : la prononciation est gérée automatiquement.
- headline_fr : titre à l'écran, 6 mots maximum, factuel.
{en_rule}- source : nom du média ; url : l'URL exacte de l'article utilisé.
- key_figure : LE chiffre clé de l'actualité s'il y en a un dans l'article (ex. {{"value": "-20 %", "label": "de risque cardiaque"}},
  {{"value": "12 000", "label": "participants à l'étude"}}). value ≤ 14 caractères, label ≤ 30 caractères.
  Si l'article ne contient aucun chiffre marquant, mets null. N'invente jamais de chiffre.
- points_fr : 3 points-clés très courts pour l'écran (un par phrase, dans le même ordre), 44 caractères maximum chacun,
  sans point final (ex. ["3 nouveaux outils de bureau", "Humains et agents IA ensemble", "Cible Microsoft 365 et Google"]).
- broll_queries_en : 3 requêtes de 2 à 4 mots anglais pour une banque de vidéos libres (Pexels) : 3 plans DIFFÉRENTS,
  concrets et visuels qui illustrent l'actualité, en mouvement, lumineux, faciles à trouver
  (ex. ["scientist microscope lab", "healthy breakfast table", "person sleeping bed"]).
  Pas de marque, pas de personne célèbre, pas de texte à l'écran, aucune image choquante ou médicale crue.
- hook_broll_query_en : 2 à 4 mots anglais pour UN plan d'accroche visuel et rassurant (ex. "doctor walking hospital", "fresh fruit closeup").
{extra}
Réponds UNIQUEMENT avec un objet JSON valide, sans texte autour, au format :
{{
  "title_fr": "titre de l'épisode",
  "hook_fr": "..."{en_hook},
  "hook_broll_query_en": "...",
  "stories": [
    {{"headline_fr": "...", "sentences_fr": ["...", "..."]{en_sent},
      "source": "...", "url": "https://...",
      "points_fr": ["...", "...", "..."],
      "key_figure": {{"value": "...", "label": "..."}} ou null, "broll_queries_en": ["...", "...", "..."]}}
  ],
  "outro_fr": "..."{en_out},
  "description": "description pour la publication (2-3 phrases en français, sans conseil médical)",
  "hashtags": ["#santé", "#science", "..."]
}}"""

PROMPTS = {"ia": PROMPT, "sante": PROMPT_SANTE}

# llm.prompt_profile: sante — words that make a health video sound like clickbait / false promises
SANTE_BANNED = re.compile(r"\b(miracles?|miraculeu\w*|révolutionnaires?|guérit|guérissent)\b",
                          re.IGNORECASE)


def prompt_profile(cfg: dict) -> str:
    name = cfg["llm"].get("prompt_profile", "ia")
    if name not in PROMPTS:
        raise ValueError(f"llm.prompt_profile must be one of {sorted(PROMPTS)}, got {name!r}")
    return name


def _en_parts(cfg: dict) -> dict:
    """Prompt fragments for the English translation — empty when subtitles.language is "fr"."""
    if not needs_en(cfg):
        return dict(en_task="", en_outro="", en_rule="", en_hook="", en_sent="", en_out="")
    return dict(
        en_task=", puis sa traduction anglaise phrase par phrase",
        en_outro=" ; outro_en : « " + (fixed_outro(cfg) or ("", ""))[1] + " »",
        en_rule="- sentences_en / hook_en / outro_en : traduction anglaise naturelle, MÊME NOMBRE de phrases que le français.\n",
        en_hook=', "hook_en": "..."', en_sent=', "sentences_en": ["...", "..."]', en_out=', "outro_en": "..."')


def _extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("no JSON object in LLM output")
    return json.loads(text[start:end + 1])


def _ask_claude_cli(prompt: str, timeout: int) -> str:
    r = subprocess.run(["claude", "-p", "--output-format", "json"], input=prompt,
                       capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"claude CLI failed: {r.stderr[-1000:]}")
    out = json.loads(r.stdout)
    if out.get("is_error"):
        raise RuntimeError(f"claude CLI error: {out.get('result')}")
    return out["result"]


def _ask_api(prompt: str, model: str, timeout: int) -> str:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY missing (put it in .env)")
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=timeout,
                      headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                               "content-type": "application/json"},
                      json={"model": model, "max_tokens": 4000,
                            "messages": [{"role": "user", "content": prompt}]})
    r.raise_for_status()
    return "".join(b.get("text", "") for b in r.json()["content"])


def _ask_ollama(prompt: str, lcfg: dict) -> str:
    """Local model through Ollama (http://localhost:11434). Free and offline, but slower / weaker."""
    r = requests.post(lcfg.get("ollama_url", "http://localhost:11434") + "/api/generate",
                      timeout=lcfg.get("ollama_timeout_sec", 2400),
                      json={"model": lcfg.get("ollama_model", "qwen2.5:3b"), "prompt": prompt,
                            "stream": False, "format": "json",
                            "options": {"num_ctx": 8192, "temperature": 0.4}})
    r.raise_for_status()
    return r.json()["response"]


def word_count(script: dict) -> int:
    parts = [script["hook_fr"], script["outro_fr"]]
    for s in script["stories"]:
        parts += s["sentences_fr"]
    return sum(len(re.findall(r"[\wÀ-ÿ'’-]+", p)) for p in parts)


def validate(script: dict, cfg: dict, candidate_urls: set[str] | None) -> list[str]:
    errs = []
    en = needs_en(cfg)
    required = ["title_fr", "hook_fr", "stories", "outro_fr"] + (["hook_en", "outro_en"] if en else [])
    for k in required:
        if not script.get(k):
            errs.append(f"missing field {k}")
    if errs:
        return errs
    n_min = cfg["news"]["min_stories"]
    if len(script["stories"]) < n_min:
        errs.append(f"only {len(script['stories'])} stories")
    for i, s in enumerate(script["stories"], 1):
        if not s.get("sentences_fr"):
            errs.append(f"story {i}: missing sentences_fr")
        elif en and len(s["sentences_fr"]) != len(s.get("sentences_en", [])):
            errs.append(f"story {i}: FR/EN sentence count differs")
        if not str(s.get("url", "")).startswith("http"):
            errs.append(f"story {i}: missing url")
        elif candidate_urls is not None and s["url"] not in candidate_urls:
            errs.append(f"story {i}: url not among the provided articles")
        if len(s.get("headline_fr", "").split()) > 8:
            errs.append(f"story {i}: headline too long")
        kf = s.get("key_figure")
        if kf is not None and (not isinstance(kf, dict) or not kf.get("value")
                               or len(str(kf["value"])) > 16 or len(str(kf.get("label", ""))) > 34):
            errs.append(f"story {i}: key_figure must be null or {{value ≤14 chars, label ≤30 chars}}")
    if prompt_profile(cfg) == "sante":
        texts = [script["hook_fr"], script.get("title_fr", ""), script.get("description", "")]
        for s in script["stories"]:
            texts += [s.get("headline_fr", "")] + s.get("sentences_fr", [])
        bad = sorted({m.group(0).lower() for t in texts for m in SANTE_BANNED.finditer(t)})
        if bad:
            errs.append(f"sensational words not allowed: {', '.join(bad)}")
    wc = word_count(script)
    lo, hi = cfg["llm"]["words_min"], cfg["llm"]["words_max"]
    if not lo <= wc <= hi:
        errs.append(f"word count {wc} not in [{lo}, {hi}]")
    return errs


def write_script(cfg: dict, articles: list[dict], date_fr: str, shorter: bool = False) -> dict:
    lcfg = cfg["llm"]
    local = lcfg["backend"] == "ollama"
    if local:  # small local models: fewer, shorter articles so it fits and stays fast
        articles = articles[: lcfg.get("ollama_max_articles", 15)]
    n = min(cfg["news"]["stories_per_video"], len(articles))
    compact = [{"source": a["source"], "also_covered_by": a.get("also", []), "title": a["title"],
                "url": a["url"], "published": a["published"],
                "summary": a["summary"][:350] if local else a["summary"]} for a in articles]
    wmin, wmax = lcfg["words_min"], lcfg["words_max"]
    if shorter:
        wmin, wmax = wmin - 15, wmax - 20
    extra = ""
    urls = {a["url"] for a in articles}
    last_err = None
    for attempt in range(1, 4):
        prompt = PROMPTS[prompt_profile(cfg)].format(date_fr=date_fr, articles=json.dumps(compact, ensure_ascii=False, indent=1),
                               n=n, wmin=wmin, wmax=wmax, extra=extra,
                               cta_fr=(fixed_outro(cfg) or ("", ""))[0], **_en_parts(cfg))
        try:
            if lcfg["backend"] == "anthropic_api":
                raw = _ask_api(prompt, lcfg["api_model"], lcfg["timeout_sec"])
            elif local:
                log.info("asking local model %s (can take several minutes)…", lcfg.get("ollama_model"))
                raw = _ask_ollama(prompt, lcfg)
            else:
                raw = _ask_claude_cli(prompt, lcfg["timeout_sec"])
            script = _extract_json(raw)
            outro = fixed_outro(cfg)
            if outro:  # fixed closing line, whatever the model wrote
                script["outro_fr"] = outro[0]
                if needs_en(cfg):
                    script["outro_en"] = outro[1]
        except Exception as e:
            last_err = str(e)
            log.warning("script attempt %d failed: %s", attempt, e)
            continue
        errs = validate(script, {**cfg, "llm": {**lcfg, "words_min": wmin, "words_max": wmax}}, urls)
        if not errs:
            log.info("script ok (%d words, %d stories)", word_count(script), len(script["stories"]))
            return script
        last_err = "; ".join(errs)
        log.warning("script attempt %d invalid: %s", attempt, last_err)
        extra = f"\nATTENTION — ta réponse précédente avait ces problèmes, corrige-les : {last_err}\n"
    raise RuntimeError(f"could not get a valid script: {last_err}")
