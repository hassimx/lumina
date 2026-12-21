"""
Request guards for the Lumina API: input limits, PDF sniffing and a small
in-memory rate limiter. Pure Python, no web framework imports, so it is easy to
test without starting the server.
"""

import ipaddress
import re
import threading
import time
from collections import defaultdict, deque

import settings

# ─── LIMITS (all overridable through environment variables) ───────────────────

MAX_TEXT_CHARS = settings.env_int("MAX_TEXT_CHARS", 600_000, minimum=1)
MAX_QUERY_CHARS = settings.env_int("MAX_QUERY_CHARS", 500, minimum=1)
MAX_PDF_PAGES = settings.env_int("MAX_PDF_PAGES", 400, minimum=1)

# requests per window, per client IP
ANALYZE_LIMIT = settings.env_int("ANALYZE_LIMIT", 6, minimum=1)
EXTRACT_LIMIT = settings.env_int("EXTRACT_LIMIT", 12, minimum=1)
RATE_WINDOW_SEC = settings.env_int("RATE_WINDOW_SEC", 600, minimum=1)

# How many proxies in front of the service append to X-Forwarded-For and are trusted.
# 0 keeps the old behaviour (first entry). With N > 0 the client is the entry N places
# from the right, because only the entries our own proxies added can be believed:
# the left part of the header is whatever the client chose to send.
TRUSTED_PROXY_HOPS = settings.env_int("TRUSTED_PROXY_HOPS", 0, minimum=0)

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BLANK_RUNS = re.compile(r"\n{3,}")


class InputError(ValueError):
    """The client sent something we refuse to process (maps to HTTP 400)."""


# ─── TEXT ─────────────────────────────────────────────────────────────────────

def clean_text(text: str) -> str:
    """Drop control characters (PDF extraction likes to leave NUL bytes),
    normalise line endings and squeeze long runs of blank lines."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_CHARS.sub("", text)
    return _BLANK_RUNS.sub("\n\n", text).strip()


def validate_analyze_input(text: str, query: str) -> tuple[str, str]:
    """Return cleaned (text, query) or raise InputError with a readable reason."""
    text = clean_text(text or "")
    query = clean_text(query or "")
    if not text:
        raise InputError("Текст пустой.")
    if not query:
        raise InputError("Задайте вопрос к тексту.")
    if len(query) > MAX_QUERY_CHARS:
        raise InputError(f"Вопрос слишком длинный (макс. {MAX_QUERY_CHARS} символов).")
    if len(text) > MAX_TEXT_CHARS:
        raise InputError(
            f"Текст слишком большой ({len(text):,} символов, макс. {MAX_TEXT_CHARS:,}). "
            "Загрузите одну главу вместо всей книги."
        )
    if len(text.split()) < 5:
        raise InputError("В тексте слишком мало слов для анализа.")
    return text, query


# ─── PDF ──────────────────────────────────────────────────────────────────────

def looks_like_pdf(raw: bytes) -> bool:
    """A real PDF has the %PDF- marker near the start. The file name and the
    content type come from the client, so they alone prove nothing."""
    return b"%PDF-" in raw[:1024]


def check_pdf_pages(pages: int) -> None:
    """Refuse a PDF with too many pages before any text is extracted: reading
    every page of a huge book keeps a small server busy for a long time."""
    if pages > MAX_PDF_PAGES:
        raise InputError(
            f"В PDF слишком много страниц ({pages}, макс. {MAX_PDF_PAGES}). "
            "Загрузите одну главу вместо всей книги."
        )


def check_extracted_size(total_chars: int) -> None:
    """Called while pages are read: stops early once the text is already longer
    than /api/analyze would accept, so the rest of the file is not parsed."""
    if total_chars > MAX_TEXT_CHARS:
        raise InputError(
            f"Текста в PDF слишком много (больше {MAX_TEXT_CHARS:,} символов). "
            "Загрузите одну главу вместо всей книги."
        )


# ─── CLIENT IDENTITY ──────────────────────────────────────────────────────────

def _valid_ip(value: str) -> str | None:
    """Return the normalised address, or None when the text is not an IP at all."""
    try:
        return str(ipaddress.ip_address(value.strip().strip("[]")))
    except ValueError:
        return None


def client_key(forwarded_for: str | None, peer: str | None, hops: int | None = None) -> str:
    """Pick the address to rate limit by.

    Behind a proxy (Render) the client address comes from X-Forwarded-For, see
    TRUSTED_PROXY_HOPS for which entry is believed. Entries that are not IP addresses
    are ignored, so a client cannot invent endless keys. Without a usable header the
    socket peer is used."""
    hops = TRUSTED_PROXY_HOPS if hops is None else max(0, hops)
    if forwarded_for:
        parts = [p.strip() for p in forwarded_for.split(",") if p.strip()]
        if parts and hops <= len(parts):
            candidate = parts[0] if hops == 0 else parts[-hops]
            ip = _valid_ip(candidate)
            if ip:
                return ip
    return (peer or "unknown")[:64]


# ─── RATE LIMITER ─────────────────────────────────────────────────────────────

class RateLimiter:
    """Sliding window limiter kept in memory. Good enough for a single
    instance; with several instances each one counts on its own."""

    def __init__(self, limit: int, window_sec: int, clock=time.monotonic):
        self.limit = limit
        self.window = window_sec
        self._clock = clock
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> float:
        """Register a hit. Returns 0 when allowed, otherwise the number of
        seconds until the oldest hit leaves the window."""
        now = self._clock()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return max(1.0, self.window - (now - hits[0]))
            hits.append(now)
            if len(self._hits) > 5000:
                self._sweep(now)
            return 0.0

    def _sweep(self, now: float) -> None:
        for k in [k for k, h in self._hits.items() if not h or now - h[-1] >= self.window]:
            del self._hits[k]


analyze_limiter = RateLimiter(ANALYZE_LIMIT, RATE_WINDOW_SEC)
extract_limiter = RateLimiter(EXTRACT_LIMIT, RATE_WINDOW_SEC)
