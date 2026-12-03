"""Hygiene checks for the two static pages: meta tags, fonts and wording.

No browser needed, the pages are plain HTML files, so the checks read them as text.
"""
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGES = ["index.html", "app.html"]

# Fonts whose zero is slashed or dotted. The pages use proportional fonts with a plain 0.
BAD_FONTS = [
    "jetbrains mono", "fira code", "source code pro", "ibm plex mono",
    "roboto mono", "space mono", "dejavu sans mono",
]


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("page", PAGES)
def test_basic_meta(page):
    html = _read(page)
    assert re.search(r'<html[^>]*\slang="ru"', html)
    assert '<meta name="viewport"' in html
    assert re.search(r"<title>[^<]{5,}</title>", html)
    assert re.search(r'<meta name="description" content="[^"]{30,}', html)
    assert 'rel="icon"' in html
    assert 'name="theme-color"' in html


@pytest.mark.parametrize("page", PAGES)
def test_share_preview_tags(page):
    html = _read(page)
    for tag in ("og:title", "og:description", "og:type"):
        assert f'property="{tag}"' in html, tag
    assert 'name="twitter:card"' in html


def test_workspace_is_not_indexed():
    assert re.search(r'<meta name="robots" content="[^"]*noindex', _read("app.html"))
    assert "noindex" not in _read("index.html")


@pytest.mark.parametrize("page", PAGES)
def test_plain_zero_fonts(page):
    html = _read(page).lower()
    for font in BAD_FONTS:
        assert font not in html, font
    assert "slashed-zero" not in html
    assert not re.search(r"font-feature-settings\s*:[^;}]*\"zero\"", html)
    assert not re.search(r"font-variant-numeric\s*:[^;}]*\bzero\b", html)
    assert not re.search(r"font-variant-numeric\s*:[^;}]*slashed", html)


@pytest.mark.parametrize("page", PAGES + ["README.md"])
def test_no_vendor_wording(page):
    text = _read(page).lower()
    for word in ("claude", "anthropic", "ai-generated", "generated with"):
        assert word not in text, word
