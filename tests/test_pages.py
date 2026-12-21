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
    assert re.search(r"<title[^>]*>[^<]{5,}</title>", html)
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


def test_intro_screen_is_wired():
    html = _read("index.html")
    for ident in ("intro", "introDemo", "introOwn", "introSkip"):
        assert f'id="{ident}"' in html, ident
    # the page behind the intro must be inert while it is open, and limits shown to visitors must match the backend
    assert "setAttribute('inert'" in html
    assert "до 600 000 знаков" in html and "PDF до 15 МБ" in html
    assert "6 разборов за 10 минут" in html


def test_intro_limits_match_backend_defaults():
    guards = (ROOT / "guards.py").read_text(encoding="utf-8")
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    assert '"MAX_TEXT_CHARS", 600_000' in guards
    assert '"ANALYZE_LIMIT", 6' in guards and '"RATE_WINDOW_SEC", 600' in guards
    assert "15 * 1024 * 1024" in main


def test_print_view_is_wired():
    html = _read("app.html")
    assert 'id="pdfBtn"' in html and 'id="printSheet"' in html
    assert "@media print" in html
    assert "beforeprint" in html and "afterprint" in html
    assert "window.print()" in html
    # the graph picture is shared by the PNG button and the print view
    assert html.count("graphSnapshot()") >= 3


def test_workspace_shows_progress_stages_in_both_languages():
    html = _read("app.html")
    assert "/api/analyze/stream" in html
    # the plain endpoint stays as a fallback for a backend without the stream
    assert "/api/analyze'" in html
    for key in ("stCached", "stChunks", "stExtract", "stGraph", "stMemory", "stRetrieve", "stAnswer", "stSchema"):
        assert len(re.findall(rf"\b{key}:", html)) == 2, key


def test_progress_stages_match_the_pipeline():
    core = (ROOT / "core.py").read_text(encoding="utf-8")
    html = _read("app.html")
    stages = set(re.findall(r'_report\(progress, "(\w+)"', core))
    assert stages == {"cached", "chunks", "extract", "graph", "memory", "retrieve", "answer", "schema"}
    for stage in stages:
        assert f"case '{stage}'" in html, stage


def test_workspace_survives_a_missing_graph_library():
    html = _read("app.html")
    # the CDN script can be blocked or offline: the graph must fall back to a list, not throw
    assert "typeof vis === 'undefined'" in html
    assert "renderGraphFallback(graph)" in html
    # the fallback builds its list with textContent, never with node names put into innerHTML
    body = html.split("function renderGraphFallback", 1)[1].split("function renderGraph(", 1)[0]
    assert "li.textContent" in body
    assert "innerHTML = n." not in body and "innerHTML += n." not in body
    assert len(re.findall(r"\bvisFail:", html)) == 2


def test_workspace_text_fields_have_a_name_in_both_languages():
    html = _read("app.html")
    # a placeholder disappears as soon as someone types, so the fields carry their own label
    for field in ("q", "srcText"):
        tag = re.search(rf'<textarea id="{field}"[^>]*>', html).group(0)
        assert 'aria-label="' in tag, field
        assert "aria-label:" in tag, field
    for key in ("qAria", "srcAria"):
        assert len(re.findall(rf"\b{key}:", html)) == 1, key  # Russian stays in the markup


def test_decorative_google_icon_is_hidden_from_screen_readers():
    html = _read("app.html")
    assert re.search(r'<svg class="google-icon"[^>]*aria-hidden="true"', html)


def test_workspace_keyboard_and_motion_basics():
    html = _read("app.html")
    # one visible focus ring for everything that has no ring of its own
    assert re.search(r":focus-visible\s*\{\s*outline:\s*2px solid", html)
    # people who ask for less motion get none
    assert re.search(r"@media \(prefers-reduced-motion: reduce\)\s*\{[^@]*animation-duration", html)
    # skip link points at a focusable landmark that exists
    assert 'class="skip-link" href="#stage"' in html
    assert re.search(r'<main class="stage" id="stage" tabindex="-1">', html)


def test_workspace_skip_link_and_toast_are_announced_in_both_languages():
    html = _read("app.html")
    assert re.search(r'id="toast" role="status" aria-live="polite"', html)
    ru = re.search(r"const RU=\{.*?\n  \};", html, re.S).group(0)
    en = re.search(r"const EN=\{.*?\n  \};", html, re.S).group(0)
    assert "skip:'" in ru and "skip:'" in en


def test_readme_screenshots_exist():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    paths = re.findall(r"\]\((docs/[^)]+\.png)\)", readme)
    assert paths, "README should show screenshots"
    for rel in paths:
        assert (ROOT / rel).is_file(), rel
