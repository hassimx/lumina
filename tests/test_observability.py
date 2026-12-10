import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import observability  # noqa: E402


def test_request_id_keeps_a_safe_client_id():
    assert observability.request_id("abc-123_DEF.456") == "abc-123_DEF.456"


def test_request_id_replaces_unsafe_or_missing_ids():
    for bad in (None, "", "short", "has space in it", "x" * 65, "line\nbreak-1234", "<script>alert(1)"):
        rid = observability.request_id(bad)
        assert len(rid) == 16 and rid.isalnum()


def test_request_ids_are_unique():
    assert observability.request_id(None) != observability.request_id(None)


def test_cache_header_only_for_api():
    assert observability.cache_header("/api/analyze") == "no-store"
    assert observability.cache_header("/api/health") == "no-store"
    assert observability.cache_header("/") is None


def test_access_line_has_no_query_or_body():
    line = observability.access_line("POST", "/api/analyze", 200, 1234.6, "abcd1234abcd1234")
    assert line == "abcd1234abcd1234 POST /api/analyze -> 200 in 1235 ms"
    assert "?" not in line


def test_levels():
    assert observability.level_for(200) == logging.INFO
    assert observability.level_for(400) == logging.INFO
    assert observability.level_for(429) == logging.WARNING
    assert observability.level_for(500) == logging.ERROR


def test_security_headers_present():
    h = observability.SECURITY_HEADERS
    assert h["X-Content-Type-Options"] == "nosniff"
    assert h["X-Frame-Options"] == "DENY"
    assert "Referrer-Policy" in h
