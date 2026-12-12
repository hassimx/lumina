"""Tests for the notes export (buildNotes in app.html), run in Node and skipped without it."""
import json
import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

LABELS = {
    "heading": "Notes", "answer": "Answer", "summary": "In short", "points": "Key points",
    "concepts": "Concepts", "links": "Links", "more": "and {n} more", "footer": "Made in Lumina",
    "types": {"concept": "concept", "method": "method"},
}


def _core() -> str:
    html = (ROOT / "app.html").read_text(encoding="utf-8")
    return html[html.index("// <notes-core>"):html.index("// </notes-core>")]


def _notes(query, data, labels=LABELS) -> str:
    script = _core() + (
        f"\nprocess.stdout.write(buildNotes({json.dumps(query)}, {json.dumps(data)}, {json.dumps(labels)}));"
    )
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return out.stdout


def _data():
    return {
        "graph": {
            "nodes": [
                {"id": "a", "name": "Atom", "type": "concept", "description": "Smallest unit.", "mentions": 2, "in_answer": False},
                {"id": "b", "name": "Electron", "type": "concept", "description": "Negative\nparticle.", "mentions": 5, "in_answer": True},
                {"id": "c", "name": "Bonding", "type": "method", "description": "", "mentions": 1, "in_answer": False},
            ],
            "edges": [
                {"from": "a", "to": "b", "label": "has", "in_answer": False},
                {"from": "b", "to": "c", "label": "makes", "in_answer": True},
                {"from": "b", "to": "ghost", "label": "dangling", "in_answer": True},
            ],
        },
        "answer": {"answer": "It is about electrons.", "summary": "Short text.", "key_points": ["One", "", "Two"]},
    }


def test_sections_and_order():
    md = _notes("What binds atoms?", _data())
    assert md.startswith("# Notes\n\n> What binds atoms?\n")
    for h in ["## Answer", "## In short", "## Key points", "## Concepts", "## Links"]:
        assert h in md
    # answer nodes first, then by mentions
    assert md.index("**Electron**") < md.index("**Atom**") < md.index("**Bonding**")
    assert "- **Electron** (concept): Negative particle." in md
    assert "- **Bonding** (method)\n" in md
    assert md.count("- One") == 1 and "- Two" in md  # empty key point dropped
    assert md.rstrip().endswith("Made in Lumina")


def test_edges_use_names_and_skip_unknown_ids():
    md = _notes("q", _data())
    assert "- Electron → Bonding (makes)" in md
    assert "- Atom → Electron (has)" in md
    assert "ghost" not in md and "dangling" not in md


def test_empty_data_does_not_crash():
    md = _notes("", {})
    assert md.startswith("# Notes")
    assert "## Concepts" not in md and "## Answer" not in md


def test_limits_are_applied():
    nodes = [{"id": f"n{i}", "name": f"N{i}", "type": "concept", "mentions": 1, "in_answer": False} for i in range(55)]
    md = _notes("q", {"graph": {"nodes": nodes, "edges": []}})
    assert md.count("- **N") == 40
    assert "and 15 more" in md


def test_unknown_node_type_has_no_label():
    data = {"graph": {"nodes": [{"id": "x", "name": "X", "type": "weird", "mentions": 1}], "edges": []}}
    assert "- **X**\n" in _notes("q", data)
