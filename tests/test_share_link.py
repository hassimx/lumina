"""Tests for the share-link code inside app.html.

The code lives in the page itself (no build step), so the test cuts the block between
the <share-core> markers out of app.html and runs it in Node. Skipped when Node is missing.
"""
import json
import pathlib
import shutil
import subprocess
import textwrap

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _core() -> str:
    html = (ROOT / "app.html").read_text(encoding="utf-8")
    start = html.index("// <share-core>")
    end = html.index("// </share-core>")
    return html[start:end]


def _run(body: str) -> object:
    script = _core() + "\n" + textwrap.dedent(body)
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


GOOD = """
const good = { v: 1, q: 'Что такое X?', d: {
  graph: {
    nodes: [
      { id: 'n1', name: 'Альфа', type: 'concept', mentions: 3, in_answer: true, description: 'первое' },
      { id: 'n2', name: 'Бета', type: 'method', mentions: 1, in_answer: false, description: '' },
    ],
    edges: [{ from: 'n1', to: 'n2', label: 'использует', in_answer: true }],
  },
  stats: { nodes: 2, edges: 1, words: 50 },
  answer: { answer: 'Ответ', summary: 'Кратко', key_points: ['a', 'b'] },
  explanation: { query_intent: 'what', path_nodes: [{ id: 'n1', name: 'Альфа', type_matched: true }] },
} };
"""


def test_round_trip_keeps_graph_and_answer():
    res = _run(GOOD + """
    packShare(good).then(t => unpackShare(t)).then(r => console.log(JSON.stringify(r)));
    """)
    assert res["query"] == "Что такое X?"
    assert [n["id"] for n in res["data"]["graph"]["nodes"]] == ["n1", "n2"]
    assert res["data"]["graph"]["edges"][0]["label"] == "использует"
    assert res["data"]["answer"]["key_points"] == ["a", "b"]
    assert res["data"]["explanation"]["path_nodes"][0]["type_matched"] is True


def test_token_is_url_safe_and_gzip_marked():
    res = _run(GOOD + """
    packShare(good).then(t => console.log(JSON.stringify(t)));
    """)
    assert res.startswith("z.")
    assert all(c.isalnum() or c in "-_." for c in res)


def test_unsafe_node_ids_are_dropped():
    res = _run(GOOD + """
    const bad = JSON.parse(JSON.stringify(good));
    bad.d.graph.nodes.push({ id: "x');alert(1);('", name: 'evil', type: 'concept' });
    bad.d.graph.nodes.push({ id: '<img src=x onerror=1>', name: 'evil2', type: 'concept' });
    console.log(JSON.stringify(cleanShared(bad).data.graph.nodes.map(n => n.id)));
    """)
    assert res == ["n1", "n2"]


def test_edges_to_unknown_nodes_are_dropped_and_types_normalised():
    res = _run(GOOD + """
    const x = JSON.parse(JSON.stringify(good));
    x.d.graph.edges.push({ from: 'n1', to: 'ghost', label: 'z' });
    x.d.graph.nodes[1].type = 'weird';
    const c = cleanShared(x);
    console.log(JSON.stringify({ edges: c.data.graph.edges.length, type: c.data.graph.nodes[1].type }));
    """)
    assert res == {"edges": 1, "type": "concept"}


def test_long_strings_and_big_graphs_are_capped():
    res = _run(GOOD + """
    const x = JSON.parse(JSON.stringify(good));
    x.d.answer.summary = 'я'.repeat(50000);
    x.d.graph.nodes = Array.from({ length: 1000 }, (_, i) => ({ id: 'n' + i, name: 'N' + i, type: 'term' }));
    x.d.graph.edges = [];
    const c = cleanShared(x);
    console.log(JSON.stringify({ s: c.data.answer.summary.length, n: c.data.graph.nodes.length }));
    """)
    assert res == {"s": 1500, "n": 300}


@pytest.mark.parametrize("payload", ["null", "{}", "{v:2}", "{v:1,d:{}}", "{v:1,d:{graph:{nodes:[]}}}", "'text'"])
def test_garbage_is_rejected(payload):
    res = _run(f"console.log(JSON.stringify(cleanShared({payload})));")
    assert res is None


def test_broken_tokens_return_null():
    res = _run("""
    Promise.all(['', 'abc', 'z.', 'z.!!!', 'z.AAAA', 'r.eyJ2IjoxfQ', 'q.abcd'].map(unpackShare))
      .then(r => console.log(JSON.stringify(r)));
    """)
    assert res == [None] * 7


def test_decompression_bomb_is_refused():
    res = _run("""
    (async () => {
      const bomb = JSON.stringify({ v: 1, pad: 'a'.repeat(5000000) });
      const t = 'z.' + toB64url(await pipeBytes(new TextEncoder().encode(bomb), new CompressionStream('gzip'), 1e9));
      console.log(JSON.stringify(await unpackShare(t)));
    })();
    """)
    assert res is None
