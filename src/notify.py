"""Push notifications via ntfy.sh. Never raises — a notify failure must not fail the render."""
import os

import requests

from .util import log


def notify(message: str, title: str | None = None, link: str | None = None):
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        log.warning("NTFY_TOPIC manquant — notification ignorée")
        return
    payload = {"topic": topic, "message": message}
    if title:
        payload["title"] = title
    if link:
        payload["click"] = link
    try:
        requests.post("https://ntfy.sh/", json=payload, timeout=10)
    except Exception as e:
        log.warning("ntfy a échoué : %s", e)
