"""The workspace page (app.html) has two interface languages, same idea as the landing page.

Russian stays in the markup, English lives in one dictionary. The page is plain HTML, so the checks read it as text.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
HTML = (ROOT / "app.html").read_text(encoding="utf-8")


def _block(name: str) -> str:
    m = re.search(r"const %s=\{(.*?)\n  \};" % name, HTML, re.S)
    assert m, name
    return m.group(1)


def _keys(block: str) -> set:
    return set(re.findall(r"(?:^|[\s,{])([A-Za-z_][A-Za-z0-9_]*):'", block))


def test_every_marked_element_has_an_english_string():
    en = _keys(_block("EN"))
    used = set(re.findall(r'data-i18n="([^"]+)"', HTML))
    for attr in re.findall(r'data-i18n-attr="([^"]+)"', HTML):
        used |= {p.split(":")[1].strip() for p in attr.split(",")}
    missing = sorted(used - en)
    assert not missing, missing


def test_script_keys_exist_in_both_languages():
    ru, en = _keys(_block("RU")), _keys(_block("EN"))
    used = set(re.findall(r"\bt\('([A-Za-z_]+)'", HTML))
    used.discard("type_")
    used |= {"type_" + x for x in ("concept", "method", "person", "term")}  # built as t('type_' + n.type)
    assert not (used - ru), sorted(used - ru)
    assert not (used - en), sorted(used - en)


def test_no_russian_left_in_the_english_dictionary():
    assert not re.search(r"[А-Яа-яЁё]", _block("EN").replace("Переключить на русский", ""))


def test_language_button_and_persistence():
    assert HTML.count("data-langbtn") >= 3  # gate, topbar, one selector in the script
    assert "lumina_lang" in HTML  # the same key as on the landing page
    assert "document.documentElement.lang=lang" in HTML


def _sample(name: str) -> str:
    m = re.search(r"const %s = \{.*?\n  \};" % name, HTML, re.S)
    assert m, name
    return m.group(0)


def test_example_is_the_same_graph_in_both_languages():
    ru, en = _sample("SAMPLE_RU"), _sample("SAMPLE_EN")
    ids = lambda s: re.findall(r"\{ id:'(n\d+)'.*?type:'(\w+)'.*?in_answer:(\w+)", s)
    assert ids(ru) == ids(en) and len(ids(ru)) == 12
    edges = lambda s: re.findall(r"from:'(\w+)',\s*to:'(\w+)'.*?in_answer:\s*(\w+)", s)
    assert edges(ru) == edges(en) and len(edges(ru)) == 14
    path = lambda s: re.findall(r"id:'(n\d+)', name:'[^']+', type_matched:(\w+)", s)
    assert path(ru) == path(en) and len(path(ru)) == 5


def test_example_text_follows_the_language():
    assert not re.search(r"[А-Яа-яЁё]", _sample("SAMPLE_EN"))
    assert re.search(r"[А-Яа-яЁё]", _sample("SAMPLE_RU"))


def test_first_question_goes_in_the_interface_language():
    # the backend answers in the language of the question, so the starter question must follow the interface
    assert "runAnalyze(t('firstQuery')" in HTML
    assert "firstQuery:'What is this text about?" in _block("EN")
