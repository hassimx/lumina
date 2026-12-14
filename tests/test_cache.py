"""Tests for cache.py and for how core.run_pipeline reuses it (no network)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cache  # noqa: E402
import core  # noqa: E402


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_key_ignores_whitespace_and_question_case():
    assert cache.text_key("a  b\n\nc") == cache.text_key("a b c ")
    assert cache.text_key("a b c") != cache.text_key("a b d")
    assert cache.answer_key("t", "What is X?") == cache.answer_key("t", "  what is  x? ")
    assert cache.answer_key("t", "one") != cache.answer_key("t", "two")


def test_entry_expires_after_ttl():
    clock = FakeClock()
    c = cache.TTLCache(4, ttl=10, clock=clock)
    c.put("k", "v")
    clock.now = 9
    assert c.get("k") == "v"
    clock.now = 10
    assert c.get("k") is None
    assert len(c) == 0


def test_least_recently_used_entry_is_dropped():
    c = cache.TTLCache(2, ttl=100, clock=FakeClock())
    c.put("a", 1)
    c.put("b", 2)
    assert c.get("a") == 1          # "a" is now fresher than "b"
    c.put("c", 3)
    assert c.get("b") is None
    assert c.get("a") == 1 and c.get("c") == 3


def test_stats_count_hits_and_misses():
    c = cache.TTLCache(2, ttl=100, clock=FakeClock())
    c.put("a", 1)
    c.get("a")
    c.get("zzz")
    assert c.stats() == {"items": 1, "max_items": 2, "hits": 1, "misses": 1}


@pytest.fixture
def fake_pipeline(monkeypatch):
    """Replace every model call with a counter so the pipeline runs offline."""
    cache.knowledge_cache.clear()
    cache.answer_cache.clear()
    calls = {"extract": 0, "memory": 0, "answer": 0, "schema": 0}

    node = {"id": "n1", "name": "Photosynthesis", "type": "concept", "description": "d",
            "mentions": 2, "merged_vector": core.text_to_vector("photosynthesis")}
    graph = {"nodes": {"n1": node}, "edges": []}

    def extract(chunks, progress=None):
        calls["extract"] += 1
        return []

    def memory(g):
        calls["memory"] += 1
        return "memory"

    def answer(mem, top, query):
        calls["answer"] += 1
        return {"answer": "a", "summary": "s", "key_points": []}

    def schema(mem, top, g, query):
        calls["schema"] += 1
        return [{"type": "concept", "title": "t", "description": "d", "connections": []}]

    monkeypatch.setattr(core, "step2_extract_entities", extract)
    monkeypatch.setattr(core, "step3_build_graph_with_vectors", lambda extracted: graph)
    monkeypatch.setattr(core, "step4_memory", memory)
    monkeypatch.setattr(core, "step6_generate_answer", answer)
    monkeypatch.setattr(core, "step6_reason_and_generate", schema)
    yield calls
    cache.knowledge_cache.clear()
    cache.answer_cache.clear()


def test_second_question_reuses_the_graph(fake_pipeline):
    first = core.run_pipeline("Plants make sugar from light.", "What is photosynthesis?")
    second = core.run_pipeline("Plants  make sugar from light.", "Who found it?")
    assert fake_pipeline["extract"] == 1 and fake_pipeline["memory"] == 1
    assert fake_pipeline["answer"] == 2 and fake_pipeline["schema"] == 2
    assert first["stats"]["cached"] is None
    assert second["stats"]["cached"] == "graph"
    assert second["stats"]["nodes"] == first["stats"]["nodes"]


def test_same_question_is_answered_from_cache(fake_pipeline):
    core.run_pipeline("Plants make sugar from light.", "What is photosynthesis?")
    again = core.run_pipeline("Plants make sugar from light.", "what is photosynthesis?")
    assert fake_pipeline["answer"] == 1
    assert again["stats"]["cached"] == "answer"
    assert again["query"] == "what is photosynthesis?"


def test_broken_schema_is_not_cached(fake_pipeline, monkeypatch):
    monkeypatch.setattr(
        core, "step6_reason_and_generate",
        lambda *a: [{"type": "error", "title": "Ошибка парсинга", "description": "x", "connections": []}],
    )
    core.run_pipeline("Plants make sugar from light.", "What is photosynthesis?")
    assert len(cache.answer_cache) == 0
    assert len(cache.knowledge_cache) == 1   # the expensive graph is still kept


def test_empty_graph_is_not_cached(fake_pipeline, monkeypatch):
    monkeypatch.setattr(core, "step3_build_graph_with_vectors", lambda e: {"nodes": {}, "edges": []})
    with pytest.raises(core.PipelineError):
        core.run_pipeline("Some text.", "Question?")
    assert len(cache.knowledge_cache) == 0
