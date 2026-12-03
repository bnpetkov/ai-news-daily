#!/usr/bin/env python3
"""Run once, on a machine with a browser (e.g. your Windows PC), to grant YouTube
upload permission to Chrono IA.

  pip install google-api-python-client google-auth-oauthlib
  python youtube_auth.py path/to/client_secret.json

Opens a browser for Google sign-in, then writes token.json next to this
script. Copy client_secret.json and token.json to the server's
~/.config/chrono-ia/ (chmod 600) so tools/youtube_upload.py can use them.
"""
import sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: youtube_auth.py client_secret.json")
    client_secret = Path(sys.argv[1])
    if not client_secret.is_file():
        sys.exit(f"introuvable : {client_secret}")
    flow = InstalledAppFlow.from_client_secrets_file(str(client_secret), SCOPES)
    creds = flow.run_local_server(port=0)
    token = Path(__file__).parent / "token.json"
    token.write_text(creds.to_json())
    token.chmod(0o600)
    print(f"OK → {token}\n"
         f"Copie ce fichier et {client_secret.name} vers ~/.config/chrono-ia/ sur le serveur, chmod 600.")


if __name__ == "__main__":
    main()
