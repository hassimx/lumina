"""Tests for settings.py and for the agreement between code, .env.example and render.yaml."""
import logging
import os
import pathlib
import re
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import settings  # noqa: E402


def test_missing_and_blank_values_give_the_default(monkeypatch):
    monkeypatch.delenv("LUMINA_T", raising=False)
    assert settings.env_int("LUMINA_T", 7) == 7
    monkeypatch.setenv("LUMINA_T", "   ")
    assert settings.env_int("LUMINA_T", 7) == 7
    assert settings.env_float("LUMINA_T", 0.5) == 0.5


def test_valid_values_are_used_and_trimmed(monkeypatch):
    monkeypatch.setenv("LUMINA_T", " 12 ")
    assert settings.env_int("LUMINA_T", 7) == 12
    monkeypatch.setenv("LUMINA_T", "0.75")
    assert settings.env_float("LUMINA_T", 0.5) == 0.75
    monkeypatch.setenv("LUMINA_T", "3")
    assert settings.env_float("LUMINA_T", 0.5) == 3.0


@pytest.mark.parametrize("bad", ["abc", "1.5", "10 000", "0x10"])
def test_malformed_integer_falls_back_and_warns(monkeypatch, caplog, bad):
    monkeypatch.setenv("LUMINA_T", bad)
    with caplog.at_level(logging.WARNING, logger="lumina.settings"):
        assert settings.env_int("LUMINA_T", 7) == 7
    assert "LUMINA_T" in caplog.text


def test_out_of_range_values_fall_back(monkeypatch, caplog):
    monkeypatch.setenv("LUMINA_T", "0")
    with caplog.at_level(logging.WARNING, logger="lumina.settings"):
        assert settings.env_int("LUMINA_T", 600, minimum=1) == 600
    monkeypatch.setenv("LUMINA_T", "500")
    assert settings.env_int("LUMINA_T", 3, minimum=1, maximum=50) == 3
    monkeypatch.setenv("LUMINA_T", "-1")
    assert settings.env_float("LUMINA_T", 0.25, minimum=0.0) == 0.25
    assert "below the minimum" in caplog.text and "above the maximum" in caplog.text


def test_nan_and_infinity_do_not_slip_through(monkeypatch):
    monkeypatch.setenv("LUMINA_T", "nan")
    assert settings.env_float("LUMINA_T", 0.5, minimum=0.0) == 0.5
    monkeypatch.setenv("LUMINA_T", "inf")
    assert settings.env_float("LUMINA_T", 0.5, minimum=0.0, maximum=60.0) == 0.5


def test_a_wrong_setting_does_not_stop_the_modules_from_loading():
    """Import guards with garbage in the environment, in a fresh interpreter."""
    import subprocess

    env = dict(os.environ, RATE_WINDOW_SEC="0", ANALYZE_LIMIT="many", CACHE_TTL_SEC="-5")
    code = "import guards, cache; print(guards.RATE_WINDOW_SEC, guards.ANALYZE_LIMIT, cache.CACHE_TTL_SEC)"
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["600", "6", "3600"]


# ─── the three places that name a setting must agree ──────────────────────────

def _code_vars() -> set[str]:
    names: set[str] = set()
    for path in ROOT.glob("*.py"):
        if path.name in {"passkey_test.py"}:
            continue
        text = path.read_text(encoding="utf-8")
        names |= set(re.findall(r'(?:environ\.get|env_int|env_float)\(\s*"([A-Z][A-Z0-9_]+)"', text))
    return names


def _example_vars() -> set[str]:
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    return set(re.findall(r"^([A-Z][A-Z0-9_]+)=", text, re.M))


def test_every_setting_the_code_reads_is_in_env_example():
    missing = _code_vars() - _example_vars()
    assert not missing, f"add to .env.example: {sorted(missing)}"


def test_env_example_has_no_setting_the_code_ignores():
    unused = _example_vars() - _code_vars()
    assert not unused, f"not read anywhere: {sorted(unused)}"


def test_render_yaml_only_sets_known_settings():
    text = (ROOT / "render.yaml").read_text(encoding="utf-8")
    keys = set(re.findall(r"- key: ([A-Z][A-Z0-9_]+)", text))
    assert keys <= _code_vars(), sorted(keys - _code_vars())


def test_render_yaml_values_match_env_example():
    example = dict(re.findall(r"^([A-Z][A-Z0-9_]+)=(.*)$", (ROOT / ".env.example").read_text(encoding="utf-8"), re.M))
    text = (ROOT / "render.yaml").read_text(encoding="utf-8")
    for key, value in re.findall(r'- key: ([A-Z][A-Z0-9_]+)\n\s+value: "?([^"\n]+)"?', text):
        assert example.get(key) == value, key
