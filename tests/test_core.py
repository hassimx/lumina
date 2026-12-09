"""Tests for the pure logic in core.py (no network, no API key needed)."""
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import core  # noqa: E402


def test_chunking_respects_chunk_size(monkeypatch):
    monkeypatch.setattr(core, "CHUNK_SIZE", 3)
    chunks = core.step1_chunk("one two three four five six seven")
    assert chunks == ["one two three", "four five six", "seven"]


def test_chunking_empty_text():
    assert core.step1_chunk("   ") == []


def test_vector_is_normalised():
    v = core.text_to_vector("mind map of a book")
    assert len(v) == 64
    assert abs(sum(x * x for x in v) - 1.0) < 1e-9


def test_vector_is_stable_across_processes():
    code = (
        "import sys; sys.path.insert(0, %r); import core; "
        "print(round(sum(core.text_to_vector('photosynthesis in leaves')[:8]), 6))"
        % os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    runs = {
        subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True, text=True, check=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
        ).stdout.strip()
        for seed in ("1", "2", "random")
    }
    assert len(runs) == 1


def test_cosine_identical_and_orthogonal():
    a = [1.0, 0.0, 0.0]
    assert core.cosine_similarity(a, a) == pytest.approx(1.0)
    assert core.cosine_similarity(a, [0.0, 1.0, 0.0]) == pytest.approx(0.0)


def test_similar_texts_score_higher_than_unrelated():
    base = core.text_to_vector("cell membrane transport")
    close = core.text_to_vector("transport across the cell membrane")
    far = core.text_to_vector("medieval trade routes")
    assert core.cosine_similarity(base, close) > core.cosine_similarity(base, far)


def test_merge_vectors():
    assert core.merge_vectors([]) == []
    merged = core.merge_vectors([[1.0, 0.0], [0.0, 1.0]])
    assert merged == pytest.approx([2 ** -0.5, 2 ** -0.5])


@pytest.mark.parametrize(
    "query, expected",
    [
        ("Кто предложил эту теорию?", "person"),
        ("Как работает алгоритм?", "method"),
        ("Что такое фотосинтез?", "term"),
        ("Почему это важно?", "concept"),
        ("who wrote it", "person"),
        ("расскажи про главу 3", None),
    ],
)
def test_detect_query_intent(query, expected):
    assert core.detect_query_intent(query) == expected


def _extracted():
    return [
        {
            "entities": [
                {"id": "n1", "name": "Photosynthesis", "type": "term", "description": "light to sugar"},
                {"id": "n2", "name": "Chlorophyll", "type": "concept", "description": "green pigment"},
            ],
            "relations": [{"from": "n1", "to": "n2", "label": "uses"}],
        },
        {
            "entities": [{"id": "n3", "name": " photosynthesis ", "type": "term", "description": ""}],
            "relations": [{"from": "n1", "to": "missing", "label": "ignored"}],
        },
    ]


def test_graph_merges_duplicate_entities_and_drops_dangling_edges():
    graph = core.step3_build_graph_with_vectors(_extracted())
    assert set(graph["nodes"]) == {"n1", "n2"}
    assert graph["nodes"]["n1"]["mentions"] == 2
    assert graph["edges"] == [{"from": "n1", "to": "n2", "label": "uses"}]
    assert "merged_vector" in graph["nodes"]["n2"]


def test_serialize_graph_hides_vectors_and_flags_answer_nodes():
    graph = core.step3_build_graph_with_vectors(_extracted())
    out = core.serialize_graph(graph, {"n1"})
    assert all("vector" not in n and "merged_vector" not in n for n in out["nodes"])
    flags = {n["id"]: n["in_answer"] for n in out["nodes"]}
    assert flags == {"n1": True, "n2": False}
    assert out["edges"][0]["in_answer"] is True


def test_retrieval_returns_top_k_sorted(monkeypatch):
    monkeypatch.setattr(core, "TOP_K", 2)
    graph = core.step3_build_graph_with_vectors(_extracted())
    top = core.step5_vector_retrieval(graph, "Что такое Photosynthesis")
    assert len(top) == 2
    assert top[0]["final_score"] >= top[1]["final_score"]
    assert top[0]["query_intent"] == "term"
    assert top[0]["name"] == "Photosynthesis"
    assert top[0]["type_matched"] is True


def test_call_without_key_raises_pipeline_error(monkeypatch):
    monkeypatch.setattr(core, "API_KEY", "")
    with pytest.raises(core.PipelineError):
        core.call_llm("sys", "user")


def test_answer_language_follows_the_question():
    assert core.answer_language("Почему образуется ионная связь?") == "ru"
    assert core.answer_language("Why does an ionic bond form?") == "en"
    assert core.answer_language("Why NaCl, почему так?") == "ru"
    assert core.answer_language("12345 ?") == "ru"  # nothing to detect: keep the old default


def test_answer_prompts_carry_the_language_note(monkeypatch):
    seen = []
    monkeypatch.setattr(core, "call_llm", lambda system, user, model=None, **kw: seen.append(system) or "{}")
    node = [{"name": "ion", "type": "term", "description": "d"}]
    core.step6_generate_answer("memory", node, "What is an ion?")
    core.step6_generate_answer("memory", node, "Что такое ион?")
    assert "in English" in seen[0]
    assert "на русском" in seen[1]
