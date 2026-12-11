"""Turn exceptions into short, fixed, friendly messages for the dashboard.

Raw exception text can contain internal details, so it is only written to the container
log; what the browser sees always comes from the fixed texts below.
"""
import logging
import socket
import urllib.error
from xml.etree.ElementTree import ParseError

import requests

log = logging.getLogger("netwatch")

HTTP_TEXT = {
    400: "the server rejected the request (400)",
    401: "refused — check the token, password or link (401)",
    403: "refused by the server (403)",
    404: "not found — the link may be wrong (404)",
    410: "removed by its owner (410 Gone) — use a different list",
    429: "too many requests — try again later (429)",
    500: "the server had an error (500)",
    502: "the server is having problems (502)",
    503: "the server is busy or down (503)",
    504: "the server timed out (504)",
}


def _status(e):
    if isinstance(e, urllib.error.HTTPError):
        return e.code
    if isinstance(e, requests.HTTPError) and e.response is not None:
        return e.response.status_code
    return None


def describe(e):
    """A fixed message for an exception (never the exception's own text)."""
    code = _status(e)
    if code is not None:
        return HTTP_TEXT.get(code, "the server answered with an error")
    if isinstance(e, (socket.timeout, TimeoutError, requests.Timeout)):
        return "it took too long to answer"
    if isinstance(e, PermissionError):
        return "no permission (check the container's network settings)"
    if isinstance(e, (urllib.error.URLError, requests.ConnectionError, ConnectionError)):
        return "couldn't connect"
    if isinstance(e, OSError):
        return "a network error happened"
    if isinstance(e, (ValueError, ParseError)):
        return "got an answer it couldn't read"
    return "something went wrong"


def logged(e, what):
    """Log the full error for the container log and return the friendly message."""
    log.warning("%s: %s", what, type(e).__name__, exc_info=log.isEnabledFor(logging.DEBUG))
    return describe(e)
