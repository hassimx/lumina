"""Reading and checking JSON that a language model returned.

Models often wrap JSON in code fences, add a sentence before or after it, or leave out
a field. This module turns such replies into clean Python values, or says "no" with None.
Pure functions, no network and no framework imports, so it is easy to test.
"""
import json
import re

MAX_ENTITIES = 8
MAX_RELATIONS = 6
ENTITY_TYPES = {"concept", "method", "person", "term"}
SCHEMA_TYPES = {"concept", "method", "term", "argument", "conclusion"}
MAX_SCHEMA_ITEMS = 12

_FENCE = re.compile(r"```(?:json)?", re.I)


def _balanced_slice(text: str, start: int) -> str | None:
    """Text from the bracket at `start` to its matching closing bracket, strings respected."""
    pairs = {"{": "}", "[": "]"}
    stack = []
    in_str = False
    escaped = False
    for pos in range(start, len(text)):
        ch = text[pos]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in pairs:
            stack.append(pairs[ch])
        elif ch in "}]":
            if not stack or stack.pop() != ch:
                return None
            if not stack:
                return text[start:pos + 1]
    return None


def extract_json(raw):
    """Parse the first JSON object or array found in `raw`. Returns None if there is none."""
    if not isinstance(raw, str):
        return None
    text = _FENCE.sub("", raw).strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    for match in re.finditer(r"[\[{]", text):
        piece = _balanced_slice(text, match.start())
        if piece is None:
            continue
        try:
            return json.loads(piece)
        except ValueError:
            continue
    return None


def _text(value, limit: int = 400) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def clean_extraction(parsed, chunk_index: int):
    """Entities and relations of one chunk, checked and with ids made unique per chunk.

    Returns None when the reply is not an object at all, so the caller can retry.
    """
    if not isinstance(parsed, dict):
        return None
    entities, known = [], set()
    for item in parsed.get("entities") or []:
        if not isinstance(item, dict):
            continue
        raw_id, name = item.get("id"), _text(item.get("name"), 120)
        if not name or not isinstance(raw_id, (str, int)) or str(raw_id).strip() == "":
            continue
        uid = f"c{chunk_index}_{str(raw_id).strip()}"
        if uid in known:
            continue
        known.add(uid)
        kind = _text(item.get("type"), 20).lower()
        entities.append({
            "id": uid,
            "type": kind if kind in ENTITY_TYPES else "concept",
            "name": name,
            "description": _text(item.get("description")),
            "chunk": chunk_index,
        })
        if len(entities) == MAX_ENTITIES:
            break
    relations = []
    for item in parsed.get("relations") or []:
        if not isinstance(item, dict):
            continue
        src, dst = item.get("from"), item.get("to")
        if not isinstance(src, (str, int)) or not isinstance(dst, (str, int)):
            continue
        src, dst = f"c{chunk_index}_{str(src).strip()}", f"c{chunk_index}_{str(dst).strip()}"
        if src not in known or dst not in known or src == dst:
            continue
        relations.append({"from": src, "to": dst, "label": _text(item.get("label"), 80) or "связан с"})
        if len(relations) == MAX_RELATIONS:
            break
    return {"entities": entities, "relations": relations}


def clean_schema(parsed):
    """List of schema items, or None when nothing usable is there."""
    if isinstance(parsed, dict):
        for key in ("schema", "nodes", "items"):
            if isinstance(parsed.get(key), list):
                parsed = parsed[key]
                break
    if not isinstance(parsed, list):
        return None
    items = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        title = _text(item.get("title") or item.get("name"), 120)
        if not title:
            continue
        kind = _text(item.get("type"), 20).lower()
        links = item.get("connections")
        links = [_text(c, 120) for c in links if isinstance(c, str) and c.strip()] if isinstance(links, list) else []
        items.append({
            "type": kind if kind in SCHEMA_TYPES else "concept",
            "title": title,
            "description": _text(item.get("description"), 600),
            "connections": links[:8],
        })
        if len(items) == MAX_SCHEMA_ITEMS:
            break
    return items or None


def clean_answer(parsed):
    """{answer, summary, key_points} with the right types, or None without an answer text."""
    if not isinstance(parsed, dict):
        return None
    answer = _text(parsed.get("answer"), 3000)
    if not answer:
        return None
    points = parsed.get("key_points")
    points = [_text(p, 400) for p in points if isinstance(p, str) and p.strip()] if isinstance(points, list) else []
    return {"answer": answer, "summary": _text(parsed.get("summary"), 800), "key_points": points[:8]}
