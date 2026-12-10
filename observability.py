"""
Request ids, security headers and access log lines for the Lumina API.
Pure Python, no framework imports, so the rules can be tested without a server.
"""

import logging
import re
import uuid

logger = logging.getLogger("lumina")

# a client may send its own id, but only a boring one: it ends up in logs and headers
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

# headers added to every API response
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def request_id(incoming: str | None) -> str:
    """Keep a sane id sent by the client (or a proxy), otherwise make a new one."""
    if incoming and _SAFE_ID.match(incoming.strip()):
        return incoming.strip()
    return uuid.uuid4().hex[:16]


def cache_header(path: str) -> str | None:
    """API answers depend on private text, so browsers and proxies must not keep them."""
    return "no-store" if path.startswith("/api/") else None


def access_line(method: str, path: str, status: int, ms: float, rid: str) -> str:
    """One log line per request. Only the path is logged: never the query string,
    the body or the text the user uploaded."""
    return f"{rid} {method} {path} -> {status} in {ms:.0f} ms"


def level_for(status: int) -> int:
    """5xx is an error, 4xx is a warning only for rate limits, the rest is info."""
    if status >= 500:
        return logging.ERROR
    if status == 429:
        return logging.WARNING
    return logging.INFO
