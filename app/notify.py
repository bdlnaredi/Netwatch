"""Phone alerts through Telegram and/or ntfy."""
import json
import logging
import threading
import urllib.parse
import urllib.request

import urllib.error

from . import db
from .errors import describe

log = logging.getLogger("netwatch.notify")


def _post(url, data, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status


def send_now(title, message):
    """Send right away. Returns a list of (channel, error or '') results."""
    results = []
    token, chat = db.get_setting("telegram_token"), db.get_setting("telegram_chat")
    if token and chat:
        try:
            body = json.dumps({"chat_id": chat, "text": f"{title}\n{message}"}).encode()
            _post(f"https://api.telegram.org/bot{token}/sendMessage", body, {"Content-Type": "application/json"})
            results.append(("Telegram", ""))
        except (urllib.error.URLError, OSError, ValueError) as e:
            results.append(("Telegram", describe(e)))
    ntfy = db.get_setting("ntfy_url")
    if ntfy:
        try:
            title_hdr = title.encode("ascii", "ignore").decode().strip() or "NetWatch"
            _post(ntfy, message.encode(), {"Title": title_hdr, "Tags": "satellite"})
            results.append(("ntfy", ""))
        except (urllib.error.URLError, OSError, ValueError) as e:
            results.append(("ntfy", describe(e)))
    for ch, err in results:
        if err:
            log.warning("%s alert failed: %s", ch, err)
    return results


def send(kind, title, message):
    """Send in the background if alerts of this kind are turned on."""
    if kind and db.get_setting(f"alert_{kind}") not in ("1",):
        return
    threading.Thread(target=send_now, args=(title, message), daemon=True).start()


def configured():
    return bool((db.get_setting("telegram_token") and db.get_setting("telegram_chat")) or db.get_setting("ntfy_url"))
