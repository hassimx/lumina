"""Reading numbers from environment variables without crashing on a typo.

A value like CHUNK_SIZE=abc or RATE_WINDOW_SEC=0 used to stop the service at import time
(or, worse, start it with a rate limiter that never lets anyone in). Here a bad value is
replaced by the default and one warning is logged, so a wrong setting in the hosting
dashboard cannot take the whole service down.
"""
import logging
import os
from typing import Optional

log = logging.getLogger("lumina.settings")


def _read(name: str, default, cast, minimum, maximum):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = cast(raw.strip())
    except (TypeError, ValueError):
        log.warning("%s=%r is not a valid number, using the default %s", name, raw, default)
        return default
    if value != value:  # NaN
        log.warning("%s is not a number, using the default %s", name, default)
        return default
    if minimum is not None and value < minimum:
        log.warning("%s=%s is below the minimum %s, using the default %s", name, value, minimum, default)
        return default
    if maximum is not None and value > maximum:
        log.warning("%s=%s is above the maximum %s, using the default %s", name, value, maximum, default)
        return default
    return value


def env_int(name: str, default: int, minimum: Optional[int] = None, maximum: Optional[int] = None) -> int:
    """Integer from the environment; default when missing, malformed or out of range."""
    return _read(name, default, int, minimum, maximum)


def env_float(name: str, default: float, minimum: Optional[float] = None, maximum: Optional[float] = None) -> float:
    """Float from the environment; default when missing, malformed or out of range."""
    return _read(name, default, float, minimum, maximum)
