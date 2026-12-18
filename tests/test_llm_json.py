"""Tests for llm_json.py: reading and checking what the language model sends back."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm_json as lj  # noqa: E402


def test_plain_json_is_read():
    assert lj.extract_json('{"a": 1}') == {"a": 1}


def test_code_fence_is_removed():
    assert lj.extract_json('```json\n[1, 2]\n```') == [1, 2]


def test_text_before_and_after_is_ignored():
    raw = 'Конечно! Вот ответ: {"answer": "да"} Надеюсь, это помогло.'
    assert lj.extract_json(raw) == {"answer": "да"}


def test_braces_inside_strings_do_not_break_the_search():
    raw = 'Результат {"answer": "множество {1, 2} и \\"скобка}\\""} конец'
    assert lj.extract_json(raw) == {"answer": 'множество {1, 2} и "скобка}"'}


def test_first_broken_piece_is_skipped():
    assert lj.extract_json('{broken: yes} then {"ok": true}') == {"ok": True}


def test_no_json_gives_none():
    for raw in ("", "   ", "just words", "{unclosed", None, 42):
        assert lj.extract_json(raw) is None


def test_extraction_gets_chunk_prefix_and_limits():
    parsed = {
        "entities": [{"id": f"e{i}", "type": "term", "name": f"N{i}", "description": "d"} for i in range(12)],
        "relations": [{"from": "e0", "to": "e1", "label": "uses"}] * 9,
    }
    out = lj.clean_extraction(parsed, 3)
    assert len(out["entities"]) == lj.MAX_ENTITIES
    assert out["entities"][0]["id"] == "c3_e0" and out["entities"][0]["chunk"] == 3
    assert len(out["relations"]) == lj.MAX_RELATIONS
    assert out["relations"][0] == {"from": "c3_e0", "to": "c3_e1", "label": "uses"}


def test_extraction_drops_bad_entities_and_dangling_relations():
    parsed = {
        "entities": [
            {"id": "a", "name": "Alpha", "type": "weird"},
            {"id": "a", "name": "Duplicate"},
            {"name": "No id"},
            {"id": "b", "name": ""},
            "not a dict",
            {"id": 7, "name": "Numeric id"},
        ],
        "relations": [
            {"from": "a", "to": "7"},
            {"from": "a", "to": "ghost"},
            {"from": "a", "to": "a"},
            {"from": "a"},
        ],
    }
    out = lj.clean_extraction(parsed, 0)
    assert [e["name"] for e in out["entities"]] == ["Alpha", "Numeric id"]
    assert out["entities"][0]["type"] == "concept"
    assert out["relations"] == [{"from": "c0_a", "to": "c0_7", "label": "связан с"}]


def test_extraction_needs_an_object():
    assert lj.clean_extraction([1, 2], 0) is None
    assert lj.clean_extraction(None, 0) is None
    assert lj.clean_extraction({}, 0) == {"entities": [], "relations": []}


def test_schema_accepts_list_or_wrapped_list():
    item = {"type": "method", "title": "Step", "description": "d", "connections": ["x", 5, ""]}
    for parsed in ([item], {"schema": [item]}):
        out = lj.clean_schema(parsed)
        assert out == [{"type": "method", "title": "Step", "description": "d", "connections": ["x"]}]


def test_schema_fixes_unknown_type_and_skips_untitled_items():
    out = lj.clean_schema([{"title": "A", "type": "???"}, {"description": "no title"}, "text"])
    assert out == [{"type": "concept", "title": "A", "description": "", "connections": []}]


def test_schema_without_items_is_none():
    assert lj.clean_schema([]) is None
    assert lj.clean_schema({"x": 1}) is None
    assert lj.clean_schema("text") is None


def test_answer_is_checked():
    out = lj.clean_answer({"answer": " Yes ", "summary": None, "key_points": ["a", 3, " ", "b"]})
    assert out == {"answer": "Yes", "summary": "", "key_points": ["a", "b"]}
    assert lj.clean_answer({"summary": "no answer"}) is None
    assert lj.clean_answer(["answer"]) is None
