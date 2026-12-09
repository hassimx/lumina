"""The landing page has two interface languages. These checks keep the two in step.

The page is a plain HTML file, so the dictionaries are read as text, no browser needed.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
HTML = (ROOT / "index.html").read_text(encoding="utf-8")


def _block(name: str) -> str:
    """Body of `const RU={...};` or `const EN={...};` inside the i18n script."""
    m = re.search(r"const %s=\{(.*?)\n  \};" % name, HTML, re.S)
    assert m, name
    return m.group(1)


def _keys(block: str) -> set:
    return set(re.findall(r"(?:^|[\s,{])([A-Za-z_][A-Za-z0-9_]*):'", block))


def test_every_marked_element_has_an_english_string():
    en = _keys(_block("EN"))
    used = set(re.findall(r'data-i18n(?:-html)?="([^"]+)"', HTML))
    for attr in re.findall(r'data-i18n-attr="([^"]+)"', HTML):
        used |= {p.split(":")[1].strip() for p in attr.split(",")}
    missing = sorted(used - en)
    assert not missing, missing


def test_script_keys_exist_in_both_languages():
    ru, en = _keys(_block("RU")), _keys(_block("EN"))
    used = set(re.findall(r"\bt\('([A-Za-z_]+)'", HTML)) | set(re.findall(r"LUM_I18N\.t\('([A-Za-z_]+)'", HTML))
    used |= {f"step{i}" for i in range(1, 7)}  # built from a counter in the loader
    used.discard("type_")
    used.discard("step")
    assert not (used - ru), sorted(used - ru)
    assert not (used - en), sorted(used - en)


def test_english_limits_match_backend_defaults():
    en = _block("EN")
    assert "up to 600,000 characters" in en and "PDF up to 15 MB" in en
    assert "6 analyses per 10 minutes" in en


def test_language_button_and_persistence():
    assert HTML.count("data-langbtn") >= 3  # two buttons in the markup, one selector in the script
    assert "lumina_lang" in HTML
    assert "document.documentElement.lang=lang" in HTML


def _demo_ids(name: str) -> list:
    m = re.search(r"const %s=\{.*?\n\};" % name, HTML, re.S)
    assert m, name
    return re.findall(r'\bid:"([a-z]+)"', m.group(0))


def test_demo_has_the_same_graph_in_both_languages():
    assert _demo_ids("DEMO") == _demo_ids("DEMO_EN")
    edges = lambda n: re.findall(r'from:"(\w+)",to:"(\w+)"', re.search(r"const %s=\{.*?\n\};" % n, HTML, re.S).group(0))
    assert edges("DEMO") == edges("DEMO_EN")


def test_demo_word_count_is_computed_not_typed():
    assert "DEMO.stats.words = DEMO_TEXT" in HTML
    assert "DEMO_EN.stats.words = DEMO_EN_TEXT" in HTML
