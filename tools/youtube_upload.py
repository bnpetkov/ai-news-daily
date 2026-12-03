#!/usr/bin/env python3
"""Upload one rendered Chrono IA episode to YouTube as a Short.

  tools/youtube_upload.py <outdir> --yes [--public]

Reads <outdir>/video.mp4 (the file) and <outdir>/publish.txt (title on the
first line, rest is description). Never uploads without --yes. Refuses if
<outdir>/published.json already exists (no double publishing). On success
writes <outdir>/published.json with the video id and URL.

Credentials: ~/.config/chrono-ia/client_secret.json + token.json (chmod 600).
Get token.json once with tools/youtube_auth.py on a machine with a browser.
"""
import argparse
import json
import sys
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

CRED_DIR = Path.home() / ".config" / "chrono-ia"
TOKEN = CRED_DIR / "token.json"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
RETRIABLE = (500, 502, 503, 504)


def load_credentials():
    if not TOKEN.is_file():
        sys.exit(f"Pas de token OAuth : {TOKEN} manquant.\n"
                 f"Lance tools/youtube_auth.py sur une machine avec navigateur, puis copie "
                 f"client_secret.json et token.json ici (chmod 600).")
    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        TOKEN.write_text(creds.to_json())
        TOKEN.chmod(0o600)
    return creds


def parse_publish_txt(text: str) -> tuple[str, str]:
    lines = text.splitlines()
    title = (lines[0].strip() if lines else "") or "Chrono IA"
    return title, text


def selftest():
    title, desc = parse_publish_txt("Mon titre\n\nDescription ligne 1\nligne 2\n")
    assert title == "Mon titre" and "ligne 2" in desc, (title, desc)
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("outdir", type=Path, nargs="?")
    ap.add_argument("--yes", action="store_true", help="confirme l'upload réel (obligatoire)")
    ap.add_argument("--public", action="store_true", help="publie en public (défaut : privé)")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if not args.outdir:
        ap.error("outdir requis")
    if not args.yes:
        sys.exit("Refus : passe --yes pour confirmer l'upload réel vers YouTube.")

    outdir = args.outdir.resolve()
    video = outdir / "video.mp4"
    publish_txt = outdir / "publish.txt"
    published = outdir / "published.json"
    meta_json = outdir / "meta.json"

    if published.is_file():
        sys.exit(f"Refus : {published} existe déjà — vidéo déjà publiée sur YouTube.")
    if not video.is_file():
        sys.exit(f"video.mp4 introuvable dans {outdir}")
    if not publish_txt.is_file():
        sys.exit(f"publish.txt introuvable dans {outdir}")

    title, description = parse_publish_txt(publish_txt.read_text(encoding="utf-8"))
    meta = {}
    if meta_json.is_file():
        try:
            meta = json.loads(meta_json.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
    synthetic = bool(meta.get("synthetic_content", True))  # Chrono IA = voix + script IA (champ écrit par run_daily.meta())

    creds = load_credentials()
    youtube = build("youtube", "v3", credentials=creds)

    body = {
        "snippet": {"title": title[:100], "description": description[:5000], "categoryId": "28"},
        "status": {
            "privacyStatus": "public" if args.public else "private",
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": synthetic,
        },
    }
    media = MediaFileUpload(str(video), mimetype="video/mp4", resumable=True)
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response, retry = None, 0
    while response is None:
        try:
            _, response = req.next_chunk()
        except Exception as e:
            status = getattr(getattr(e, "resp", None), "status", None)
            if status in RETRIABLE and retry < 5:
                retry += 1
                continue
            sys.exit(f"Échec de l'upload : {e}")

    video_id = response["id"]
    url = f"https://youtu.be/{video_id}"
    published.write_text(json.dumps({"id": video_id, "url": url,
                                     "privacyStatus": body["status"]["privacyStatus"]}, indent=1), encoding="utf-8")
    print(f"OK → {url}")


if __name__ == "__main__":
    main()
