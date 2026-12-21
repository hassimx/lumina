"""
Small in-memory cache for the Lumina pipeline.

Building the graph from a text costs many model calls, but asking a second
question about the same text does not need to repeat that work. This module
holds the pieces: a thread-safe LRU cache with a time limit, and helpers that
make stable keys from a text and a question. No framework imports, so it can be
tested without a server or an API key.
"""

import hashlib
import re
import threading
import time
from collections import OrderedDict

import settings

# ─── SETTINGS (all overridable through environment variables) ─────────────────

CACHE_TTL_SEC = settings.env_int("CACHE_TTL_SEC", 3600, minimum=1)
KNOWLEDGE_CACHE_SIZE = settings.env_int("KNOWLEDGE_CACHE_SIZE", 8, minimum=1)
ANSWER_CACHE_SIZE = settings.env_int("ANSWER_CACHE_SIZE", 64, minimum=1)

_SPACES = re.compile(r"\s+")


# ─── KEYS ─────────────────────────────────────────────────────────────────────

def _norm(text: str) -> str:
    """Collapse whitespace so that harmless differences do not change the key."""
    return _SPACES.sub(" ", text).strip()


def text_key(text: str) -> str:
    """Stable key for a document: same words, same key."""
    return hashlib.sha256(_norm(text).encode("utf-8")).hexdigest()


def answer_key(text: str, query: str) -> str:
    """Stable key for a document plus a question. Case of the question is ignored."""
    return text_key(text) + ":" + hashlib.sha256(_norm(query).lower().encode("utf-8")).hexdigest()[:24]


# ─── CACHE ────────────────────────────────────────────────────────────────────

class TTLCache:
    """Least-recently-used cache where every entry also expires after `ttl` seconds."""

    def __init__(self, max_items: int, ttl: float, clock=time.monotonic):
        self.max_items = max(1, max_items)
        self.ttl = ttl
        self._clock = clock
        self._data: "OrderedDict[str, tuple[float, object]]" = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: str):
        """Return the stored value, or None when it is missing or too old."""
        now = self._clock()
        with self._lock:
            item = self._data.get(key)
            if item is None:
                self.misses += 1
                return None
            stored_at, value = item
            if now - stored_at >= self.ttl:
                del self._data[key]
                self.misses += 1
                return None
            self._data.move_to_end(key)
            self.hits += 1
            return value

    def put(self, key: str, value) -> None:
        now = self._clock()
        with self._lock:
            self._data[key] = (now, value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_items:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def stats(self) -> dict:
        with self._lock:
            return {
                "items": len(self._data),
                "max_items": self.max_items,
                "hits": self.hits,
                "misses": self.misses,
            }


knowledge_cache = TTLCache(KNOWLEDGE_CACHE_SIZE, CACHE_TTL_SEC)
answer_cache = TTLCache(ANSWER_CACHE_SIZE, CACHE_TTL_SEC)
