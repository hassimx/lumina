"""Tests for guards.py: input limits, PDF sniffing and the rate limiter."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import guards  # noqa: E402


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_clean_text_removes_control_chars_and_blank_runs():
    raw = "Hello\x00 world\r\n\r\n\r\n\r\nnext\x07 line  "
    assert guards.clean_text(raw) == "Hello world\n\nnext line"


def test_validate_accepts_normal_input():
    text, query = guards.validate_analyze_input("one two three four five six", "  what is it?  ")
    assert text == "one two three four five six"
    assert query == "what is it?"


@pytest.mark.parametrize(
    "text, query",
    [
        ("", "question"),
        ("   \n  ", "question"),
        ("one two three four five six", ""),
        ("one two three four five six", "\x00\x01"),
        ("too short", "question"),
    ],
)
def test_validate_rejects_empty_or_tiny_input(text, query):
    with pytest.raises(guards.InputError):
        guards.validate_analyze_input(text, query)


def test_validate_rejects_long_query(monkeypatch):
    monkeypatch.setattr(guards, "MAX_QUERY_CHARS", 10)
    with pytest.raises(guards.InputError):
        guards.validate_analyze_input("one two three four five six", "x" * 11)


def test_validate_rejects_huge_text(monkeypatch):
    monkeypatch.setattr(guards, "MAX_TEXT_CHARS", 50)
    with pytest.raises(guards.InputError) as err:
        guards.validate_analyze_input("word " * 40, "question")
    assert "главу" in str(err.value)


def test_pdf_page_limit(monkeypatch):
    monkeypatch.setattr(guards, "MAX_PDF_PAGES", 10)
    guards.check_pdf_pages(10)
    with pytest.raises(guards.InputError) as err:
        guards.check_pdf_pages(11)
    assert "11" in str(err.value) and "главу" in str(err.value)


def test_extracted_size_limit_stops_early(monkeypatch):
    monkeypatch.setattr(guards, "MAX_TEXT_CHARS", 100)
    guards.check_extracted_size(100)
    with pytest.raises(guards.InputError):
        guards.check_extracted_size(101)


def test_looks_like_pdf():
    assert guards.looks_like_pdf(b"%PDF-1.7\n...")
    assert guards.looks_like_pdf(b"\xef\xbb\xbf%PDF-1.4")
    assert not guards.looks_like_pdf(b"PK\x03\x04 zip file")
    assert not guards.looks_like_pdf(b"")


def test_client_key_prefers_first_forwarded_address():
    assert guards.client_key("203.0.113.5, 10.0.0.1", "10.0.0.1") == "203.0.113.5"
    assert guards.client_key(None, "10.0.0.1") == "10.0.0.1"
    assert guards.client_key("", None) == "unknown"


def test_rate_limiter_blocks_after_limit_and_recovers():
    clock = FakeClock()
    rl = guards.RateLimiter(limit=2, window_sec=60, clock=clock)
    assert rl.check("a") == 0
    clock.now += 10
    assert rl.check("a") == 0
    clock.now += 10
    wait = rl.check("a")
    assert wait == pytest.approx(40)
    # a different client is not affected
    assert rl.check("b") == 0
    # after the oldest hit leaves the window there is room again
    clock.now += 41
    assert rl.check("a") == 0


def test_rate_limiter_blocked_hits_do_not_extend_the_wait():
    clock = FakeClock()
    rl = guards.RateLimiter(limit=1, window_sec=100, clock=clock)
    assert rl.check("a") == 0
    clock.now += 30
    assert rl.check("a") == pytest.approx(70)
    clock.now += 30
    assert rl.check("a") == pytest.approx(40)


def test_rate_limiter_sweeps_old_keys():
    clock = FakeClock()
    rl = guards.RateLimiter(limit=1, window_sec=10, clock=clock)
    for i in range(5001):
        rl.check(f"ip{i}")
    clock.now += 20
    rl.check("fresh")
    assert len(rl._hits) < 100
