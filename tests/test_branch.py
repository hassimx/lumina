"""Tests for the branch-collapse logic inside app.html (run in Node, skipped without it)."""
import json
import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _core() -> str:
    html = (ROOT / "app.html").read_text(encoding="utf-8")
    return html[html.index("// <branch-core>"):html.index("// </branch-core>")]


def _branch(nodes, edges, target):
    script = _core() + (
        f"\nconsole.log(JSON.stringify(branchOf({json.dumps(nodes)}, {json.dumps(edges)}, {json.dumps(target)}).sort()));"
    )
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def N(i, mentions=1, in_answer=False):
    return {"id": i, "mentions": mentions, "in_answer": in_answer}


def E(a, b):
    return {"from": a, "to": b}


def test_cut_vertex_hides_whole_side():
    # a - b - c - d, with a being the anchor (in the answer). Removing c cuts d off.
    nodes = [N("a", 5, True), N("b"), N("c"), N("d")]
    edges = [E("a", "b"), E("b", "c"), E("c", "d")]
    assert _branch(nodes, edges, "c") == ["d"]
    assert _branch(nodes, edges, "b") == ["c", "d"]


def test_cycle_has_no_cut_falls_back_to_leaves():
    nodes = [N("a", 5, True), N("b"), N("c"), N("leaf")]
    edges = [E("a", "b"), E("b", "c"), E("c", "a"), E("a", "leaf")]
    assert _branch(nodes, edges, "a") == ["leaf"]
    assert _branch(nodes, edges, "b") == []


def test_unknown_or_single_node():
    assert _branch([N("a")], [], "a") == []
    assert _branch([N("a"), N("b")], [E("a", "b")], "zzz") == []


def test_anchor_is_never_hidden():
    nodes = [N("a", 9, True), N("b"), N("c")]
    edges = [E("a", "b"), E("a", "c")]
    # asking to collapse the anchor itself: leaves b and c are returned, a stays
    assert "a" not in _branch(nodes, edges, "a")


def test_self_loops_and_dangling_edges_ignored():
    nodes = [N("a", 3, True), N("b")]
    edges = [E("a", "a"), E("a", "ghost"), E("a", "b")]
    assert _branch(nodes, edges, "a") == ["b"]
