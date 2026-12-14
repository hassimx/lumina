"""Tests for the progress stream and for the pipeline stages it reports (no network)."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cache  # noqa: E402
import core  # noqa: E402
import streaming  # noqa: E402


def _events(chunks):
    return [json.loads(line) for line in b"".join(chunks).decode("utf-8").splitlines()]


def test_encode_is_one_utf8_line():
    raw = streaming.encode({"event": "progress", "stage": "graph", "note": "связи"})
    assert raw.endswith(b"\n") and raw.count(b"\n") == 1
    assert json.loads(raw)["note"] == "связи"


def test_stream_reports_progress_then_result():
    def run(text, query, progress):
        progress({"stage": "chunks", "total": 2})
        progress({"stage": "extract", "done": 0, "total": 2})
        return {"query": query, "answer": {"answer": "a"}}

    events = _events(streaming.stream_pipeline("text", "q", run=run))
    assert [e["event"] for e in events] == ["progress", "progress", "result"]
    assert events[0]["stage"] == "chunks" and events[1]["done"] == 0
    assert events[-1]["data"]["query"] == "q"


def test_expected_pipeline_error_becomes_a_400_line():
    def run(text, query, progress):
        raise core.PipelineError("Пустой запрос")

    events = _events(streaming.stream_pipeline("text", "q", run=run))
    assert events == [{"event": "error", "status": 400, "detail": "Пустой запрос"}]


def test_unexpected_error_leaks_only_its_type():
    def run(text, query, progress):
        raise KeyError("secret internal detail")

    events = _events(streaming.stream_pipeline("text", "q", run=run))
    assert events[0]["status"] == 500
    assert "KeyError" in events[0]["detail"] and "secret" not in events[0]["detail"]


@pytest.fixture
def offline_pipeline(monkeypatch):
    cache.knowledge_cache.clear()
    cache.answer_cache.clear()
    node = {"id": "n1", "name": "Photosynthesis", "type": "concept", "description": "d",
            "mentions": 2, "merged_vector": core.text_to_vector("photosynthesis")}
    graph = {"nodes": {"n1": node}, "edges": []}
    monkeypatch.setattr(core, "CHUNK_SIZE", 2)
    monkeypatch.setattr(core, "CHUNK_DELAY", 0)
    monkeypatch.setattr(core, "call_llm", lambda *a, **k: '{"entities": [], "relations": []}')
    monkeypatch.setattr(core, "step3_build_graph_with_vectors", lambda extracted: graph)
    monkeypatch.setattr(core, "step4_memory", lambda g: "memory")
    monkeypatch.setattr(core, "step6_generate_answer", lambda m, t, q: {"answer": "a", "summary": "s", "key_points": []})
    monkeypatch.setattr(
        core, "step6_reason_and_generate",
        lambda m, t, g, q: [{"type": "concept", "title": "t", "description": "d", "connections": []}],
    )
    yield
    cache.knowledge_cache.clear()
    cache.answer_cache.clear()


def test_pipeline_stages_come_in_order(offline_pipeline):
    seen = []
    core.run_pipeline("one two three four five", "What?", progress=seen.append)
    stages = [s["stage"] for s in seen]
    assert stages[0] == "chunks" and seen[0]["total"] == 3
    assert stages[1:4] == ["extract"] * 3
    assert [s["done"] for s in seen[1:4]] == [0, 1, 2]
    assert stages[4:] == ["graph", "memory", "retrieve", "answer", "schema"]


def test_second_question_on_same_text_reports_cached_graph(offline_pipeline):
    core.run_pipeline("one two three four five", "What?")
    seen = []
    core.run_pipeline("one two three four five", "Who?", progress=seen.append)
    assert [s["stage"] for s in seen] == ["cached", "retrieve", "answer", "schema"]


def test_same_question_is_reported_as_cached_answer(offline_pipeline):
    core.run_pipeline("one two three four five", "What?")
    seen = []
    core.run_pipeline("one two three four five", "What?", progress=seen.append)
    assert [s["stage"] for s in seen] == ["cached"]


def test_broken_callback_does_not_stop_the_run(offline_pipeline):
    def bad(info):
        raise RuntimeError("ui is gone")

    result = core.run_pipeline("one two three four five", "What?", progress=bad)
    assert result["answer"]["answer"] == "a"
