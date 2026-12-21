"""
Lum / Lumina — ядро GraphRAG пайплайна (веб-версия).

Отличия от консольного graphrag_vectors.py:
  • Ключ Gemini читается из переменной окружения GEMINI_API_KEY (не хардкод).
  • Убраны print-спам, запись в файлы и matplotlib-визуализация — это не нужно API.
  • run_pipeline() возвращает чистый dict, готовый к отдаче как JSON.
  • Добавлен "explain path" — какие узлы/рёбра привели к ответу (для подсветки в графе).

Датафлоу:
  Текст → чанки → сущности+связи (LIGHT) → граф+векторы
       → глобальная память (LIGHT) → векторный поиск топ-K
       → ответ + схема (POWER)
"""

import re
import json
import time
import math
import os
import zlib
import requests
from collections import defaultdict

import cache
import llm_json
import settings

# ─── КОНФИГ ───────────────────────────────────────────────────────────────────

API_KEY = os.environ.get("GEMINI_API_KEY", "")
API_URL     = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"

# Основные модели — теперь Gemini (через его OpenAI-совместимый эндпоинт,
# поэтому call_llm/_call_one_model менять не пришлось).
LIGHT_MODEL  = os.environ.get("LIGHT_MODEL", "gemini-2.5-flash-lite")
POWER_MODEL  = os.environ.get("POWER_MODEL", "gemini-2.5-flash")

# Fallback-модели: если основная вернула ошибку/недоступна, пробуем эти по порядку.
LIGHT_FALLBACKS = [m.strip() for m in os.environ.get(
    "LIGHT_FALLBACKS", "gemini-2.5-flash").split(",") if m.strip()]
POWER_FALLBACKS = [m.strip() for m in os.environ.get(
    "POWER_FALLBACKS", "gemini-2.5-pro").split(",") if m.strip()]

CHUNK_SIZE   = settings.env_int("CHUNK_SIZE", 300, minimum=20)
TOP_K        = settings.env_int("TOP_K", 3, minimum=1, maximum=50)

# Пауза между вызовами модели при извлечении. На платном тарифе лимиты выше,
# поэтому по умолчанию небольшая (быстрее демо). На free-tier подними до 2.
CHUNK_DELAY  = settings.env_float("CHUNK_DELAY", 0.5, minimum=0.0, maximum=60.0)


class PipelineError(Exception):
    """Ошибка выполнения пайплайна, которую отдаём клиенту как 4xx/5xx."""


# ─── ВЫЗОВ LLM ─────────────────────────────────────────────────────────────────

def _call_one_model(system: str, user: str, model: str, retries: int = 3) -> str:
    """Один вызов ОДНОЙ модели с ретраями на rate-limit и таймаут.
    Бросает PipelineError, если модель так и не ответила."""
    if not API_KEY:
        raise PipelineError("GEMINI_API_KEY не задан в переменных окружения")

    for attempt in range(retries + 1):
        try:
            r = requests.post(
                API_URL,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {API_KEY}",
                },
                json={
                    "model": model,
                    "max_tokens": 800,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user",   "content": user},
                    ],
                },
                timeout=60,
            )
            data = r.json()
            if not r.ok:
                msg = data.get("error", {}).get("message", "API error")
                lower = msg.lower()
                is_rate_limit = "rate limit" in lower or "rate_limit" in lower or "tpm" in lower
                if is_rate_limit and attempt < retries:
                    wait = 12.0
                    m = re.search(r"try again in ([0-9]+(?:\.[0-9]+)?)s", msg, re.IGNORECASE)
                    if m:
                        wait = float(m.group(1)) + 3.0
                    time.sleep(wait)
                    continue
                raise PipelineError(msg)
            return data["choices"][0]["message"]["content"]
        except requests.exceptions.Timeout:
            if attempt < retries:
                time.sleep(4 + attempt * 3)
                continue
            raise PipelineError(f"Таймаут запроса к Gemini API (модель {model})")
        except requests.exceptions.RequestException as e:
            raise PipelineError(f"Сетевая ошибка при обращении к Gemini: {e}")
    raise PipelineError(f"Все попытки обращения к модели {model} исчерпаны")


def call_llm(system: str, user: str, model: str = POWER_MODEL,
             fallbacks: list[str] | None = None, retries: int = 3) -> str:
    """
    Вызывает модель, а при её недоступности — по очереди fallback-модели.
    Если fallbacks не переданы, сами подбираем по «весу» модели:
    POWER_MODEL → POWER_FALLBACKS, иначе → LIGHT_FALLBACKS.
    Это страховка для живого демо: одна икнувшая модель не роняет весь прогон.
    """
    if not API_KEY:
        raise PipelineError("GEMINI_API_KEY не задан в переменных окружения")

    if fallbacks is None:
        fallbacks = POWER_FALLBACKS if model == POWER_MODEL else LIGHT_FALLBACKS

    # порядок попыток: основная модель, затем fallback'и (без дублей)
    chain = [model] + [m for m in fallbacks if m != model]

    last_error: Exception | None = None
    for i, m in enumerate(chain):
        try:
            return _call_one_model(system, user, m, retries=retries)
        except PipelineError as e:
            last_error = e
            # нет ключа — сменой модели не лечится, дальше не пробуем
            if "GEMINI_API_KEY" in str(e):
                raise
            # иначе пробуем следующую модель в цепочке
            if i < len(chain) - 1:
                continue
    raise PipelineError(f"Все модели недоступны. Последняя ошибка: {last_error}")


_JSON_REMINDER = "\n\nПредыдущий ответ нельзя было разобрать. Верни только JSON, без пояснений и markdown."


def ask_json(system: str, user: str, model: str, clean, *clean_args):
    """
    Calls the model and returns (value, raw): the reply checked by `clean`, or None
    for the value when it is still unusable after one more try. `raw` is the last text.
    """
    raw = ""
    for attempt in range(2):
        raw = call_llm(system=system + (_JSON_REMINDER if attempt else ""), user=user, model=model)
        value = clean(llm_json.extract_json(raw), *clean_args)
        if value is not None:
            return value, raw
    return None, raw


# ─── ВЕКТОРЫ (hash-based эмбеддинги без внешних библиотек) ────────────────────

def text_to_vector(text: str, dim: int = 64) -> list[float]:
    vector = [0.0] * dim
    for word in text.lower().split():
        # crc32 instead of hash(): the built-in hash is salted per process,
        # so vectors would differ between restarts and workers
        word_hash = zlib.crc32(word.encode("utf-8"))
        for i, char in enumerate(word):
            idx = (ord(char) * 31 + i * 17 + word_hash) % dim
            vector[idx] += 1.0 / (len(word) + 1)
    magnitude = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / magnitude for v in vector]


def cosine_similarity(v1: list[float], v2: list[float]) -> float:
    dot = sum(a * b for a, b in zip(v1, v2))
    mag1 = math.sqrt(sum(a * a for a in v1)) or 1.0
    mag2 = math.sqrt(sum(b * b for b in v2)) or 1.0
    return dot / (mag1 * mag2)


def merge_vectors(vectors: list[list[float]]) -> list[float]:
    if not vectors:
        return []
    dim = len(vectors[0])
    merged = [sum(v[i] for v in vectors) / len(vectors) for i in range(dim)]
    magnitude = math.sqrt(sum(v * v for v in merged)) or 1.0
    return [v / magnitude for v in merged]


# ─── ШАГ 1: ЧАНКИ ─────────────────────────────────────────────────────────────

def _report(progress, stage: str, **info) -> None:
    """Tell the caller which stage the pipeline is in. A broken callback never stops a run."""
    if progress is None:
        return
    try:
        progress({"stage": stage, **info})
    except Exception:
        pass


def step1_chunk(text: str) -> list[str]:
    words = text.strip().split()
    return [" ".join(words[i:i + CHUNK_SIZE]) for i in range(0, len(words), CHUNK_SIZE)]


# ─── ШАГ 2: ИЗВЛЕЧЕНИЕ СУЩНОСТЕЙ ─────────────────────────────────────────────

def step2_extract_entities(chunks: list[str], progress=None) -> list[dict]:
    all_entities = []
    for i, chunk in enumerate(chunks):
        _report(progress, "extract", done=i, total=len(chunks))
        parsed, _ = ask_json(
            """Извлеки сущности и связи из научного текста.
Ответь ТОЛЬКО валидным JSON без markdown:
{
  "entities": [
    {"id": "short_id", "type": "concept|method|person|term", "name": "...", "description": "кратко"}
  ],
  "relations": [
    {"from": "id", "to": "id", "label": "тип связи"}
  ]
}
Максимум 8 сущностей, 6 связей. Только важные.""",
            f"Текст:\n{chunk}",
            LIGHT_MODEL,
            llm_json.clean_extraction,
            i,
        )
        if parsed is not None:  # a chunk that stays unreadable is skipped, the run goes on
            all_entities.append(parsed)
        if CHUNK_DELAY:
            time.sleep(CHUNK_DELAY)
    return all_entities


# ─── ШАГ 3: ГРАФ + ВЕКТОРЫ ────────────────────────────────────────────────────

def step3_build_graph_with_vectors(extracted: list[dict]) -> dict:
    nodes, edges, name_to_id = {}, [], {}

    for chunk_data in extracted:
        for entity in chunk_data.get("entities", []):
            name_norm = entity["name"].strip().lower()
            if name_norm in name_to_id:
                nodes[name_to_id[name_norm]]["mentions"] += 1
            else:
                name_to_id[name_norm] = entity["id"]
                vector = text_to_vector(entity["name"] + " " + entity.get("description", ""))
                nodes[entity["id"]] = {
                    "id":          entity["id"],
                    "name":        entity["name"],
                    "type":        entity.get("type", "concept"),
                    "description": entity.get("description", ""),
                    "mentions":    1,
                    "vector":      vector,
                }
        for rel in chunk_data.get("relations", []):
            if rel["from"] in nodes and rel["to"] in nodes:
                edges.append({
                    "from":  rel["from"],
                    "to":    rel["to"],
                    "label": rel.get("label", "связан с"),
                })

    for node_id, node in nodes.items():
        neighbor_ids = (
            [e["to"] for e in edges if e["from"] == node_id]
            + [e["from"] for e in edges if e["to"] == node_id]
        )
        neighbor_vectors = [nodes[nid]["vector"] for nid in neighbor_ids if nid in nodes]
        node["merged_vector"] = (
            merge_vectors([node["vector"]] + neighbor_vectors)
            if neighbor_vectors else node["vector"]
        )

    return {"nodes": nodes, "edges": edges}


# ─── ШАГ 4: ГЛОБАЛЬНАЯ ПАМЯТЬ ─────────────────────────────────────────────────

def step4_memory(graph: dict) -> str:
    top_nodes = sorted(graph["nodes"].values(), key=lambda x: x["mentions"], reverse=True)[:12]
    nodes_text = "\n".join(
        f"- [{n['type']}] {n['name']}: {n['description']} (упомянут {n['mentions']} раз)"
        for n in top_nodes
    )
    edges_text = "\n".join(f"- {e['from']} → {e['to']}: {e['label']}" for e in graph["edges"][:15])
    return call_llm(
        system="""Ты — модель глобальной памяти. Запомни граф знаний научного текста.
Выдели ключевые концепции, методы, связи между ними.
Кратко, по-русски, структурированно.""",
        user=f"УЗЛЫ:\n{nodes_text}\n\nСВЯЗИ:\n{edges_text}",
        model=LIGHT_MODEL,
    )


# ─── ШАГ 5: ВЕКТОРНЫЙ ПОИСК (type-aware) ──────────────────────────────────────
#
# Идея из «Memory Matters» (AAAI): чистый similarity-поиск деградирует, если
# не учитывать ТИП того, что ищем. Метаданные (здесь — тип узла графа)
# работают как дополнительный фильтр/буст поверх косинуса.
#
# Мы определяем «намерение» вопроса по ключевым словам и слегка повышаем скор
# узлов подходящего типа. Это не заменяет векторный поиск, а корректирует его.

# Насколько бустить узел правильного типа (0.25 = +25% к скору). В env: TYPE_BOOST.
TYPE_BOOST = settings.env_float("TYPE_BOOST", 0.25, minimum=0.0, maximum=5.0)

# Маркеры намерения вопроса → какой тип узла релевантен.
# Порядок важен: первый сработавший маркер выигрывает.
_INTENT_MARKERS: list[tuple[str, tuple[str, ...]]] = [
    ("person", ("кто ", "кем ", "автор", "предложил", "изобрел", "изобрёл",
                "создал", "разработал", "who ")),
    ("method", ("как работает", "каким образом", "как устроен", "механизм",
                "метод", "алгоритм", "процесс", "how ")),
    ("term",   ("что такое", "что означает", "определение", "чем является",
                "what is", "define")),
    ("concept",("почему", "зачем", "в чём смысл", "в чем смысл", "идея", "why ")),
]


def detect_query_intent(query: str) -> str | None:
    """Грубо определяет, узел какого типа вероятнее всего отвечает на вопрос.
    Возвращает тип ('person'|'method'|'term'|'concept') или None, если непонятно."""
    q = query.lower()
    for node_type, markers in _INTENT_MARKERS:
        if any(m in q for m in markers):
            return node_type
    return None


def answer_language(query: str) -> str:
    """Язык ответа по вопросу: 'ru', если в нём заметная доля кириллицы, иначе 'en'."""
    letters = [c for c in query if c.isalpha()]
    if not letters:
        return "ru"
    cyr = sum(1 for c in letters if "а" <= c.lower() <= "я" or c.lower() == "ё")
    return "ru" if cyr / len(letters) >= 0.3 else "en"


_LANG_NOTE = {
    "ru": "Пиши все значения на русском языке.",
    "en": "Write all values in English, even though these instructions are in Russian.",
}


def step5_vector_retrieval(graph: dict, query: str) -> list[dict]:
    query_vector = text_to_vector(query)
    intent_type = detect_query_intent(query)

    scored = []
    for node in graph["nodes"].values():
        sim = cosine_similarity(query_vector, node["merged_vector"])
        # базовый скор: сходство × буст за частоту упоминаний
        final_score = sim * (1 + 0.1 * node["mentions"])
        # type-aware буст: если тип узла совпал с намерением вопроса
        type_matched = intent_type is not None and node.get("type") == intent_type
        if type_matched:
            final_score *= (1 + TYPE_BOOST)
        scored.append({
            **node,
            "similarity":   round(sim, 4),
            "final_score":  final_score,
            "type_matched": type_matched,   # ← для explainability / демо
        })

    scored.sort(key=lambda x: x["final_score"], reverse=True)
    top = scored[:TOP_K]
    # прикрепим определённое намерение к каждому узлу (пригодится выше по стеку)
    for n in top:
        n["query_intent"] = intent_type
    return top


# ─── ШАГ 6: ОТВЕТ + СХЕМА ─────────────────────────────────────────────────────

def step6_reason_and_generate(memory: str, top_nodes: list[dict], graph: dict, query: str) -> list[dict]:
    top_ids = {n["id"] for n in top_nodes}
    relevant_edges = [e for e in graph["edges"] if e["from"] in top_ids or e["to"] in top_ids]
    nodes_text = "\n".join(
        f"[{n['type']}] {n['name']} (сходство с запросом: {n['similarity']}): {n['description']}"
        for n in top_nodes
    )
    edges_text = "\n".join(f"- {e['from']} → {e['to']}: {e['label']}" for e in relevant_edges[:15])
    schema, _ = ask_json(
        """Ты — мощная модель в GraphRAG. На основе памяти и найденных узлов:
1. Рассуди о связях между понятиями
2. Построй структурную схему научного текста
Ответь ТОЛЬКО JSON-массивом без markdown:
[{"type":"concept|method|term|argument|conclusion","title":"...","description":"...","connections":["..."]}]
6-10 узлов.\n""" + _LANG_NOTE[answer_language(query)],
        f"ГЛОБАЛЬНАЯ ПАМЯТЬ:\n{memory}\n\nНАЙДЕННЫЕ УЗЛЫ (по векторному поиску):\n{nodes_text}\n\nСВЯЗИ:\n{edges_text}\n\nЗАПРОС: {query}",
        POWER_MODEL,
        llm_json.clean_schema,
    )
    if schema is None:
        # the page shows a short note for this marker, the model text is not passed on
        return [{"type": "error", "title": "Ошибка парсинга", "description": "", "connections": []}]
    return schema


def step6_generate_answer(memory: str, top_nodes: list[dict], query: str) -> dict:
    nodes_text = "\n".join(f"- {n['name']} ({n['type']}): {n['description']}" for n in top_nodes)
    answer, raw = ask_json(
        """Ты — преподаватель, который объясняет студенту научный текст просто и понятно.
Ответь строго валидным JSON без markdown.
{
  "answer": "краткий ответ на вопрос",
  "summary": "одно-два предложения, в которых поясняется, как связаны ключевые понятия",
  "key_points": ["важный факт 1", "важный факт 2", "важный факт 3"]
}
""" + _LANG_NOTE[answer_language(query)],
        f"ГЛОБАЛЬНАЯ ПАМЯТЬ:\n{memory}\n\nТОП-УЗЛЫ:\n{nodes_text}\n\nЗАПРОС: {query}",
        POWER_MODEL,
        llm_json.clean_answer,
    )
    if answer is None:
        # still no JSON: show what the model wrote as plain text rather than nothing
        return {"answer": raw.strip(), "summary": "", "key_points": []}
    return answer


# ─── СЕРИАЛИЗАЦИЯ ГРАФА ДЛЯ ФРОНТА ────────────────────────────────────────────

def serialize_graph(graph: dict, top_ids: set[str]) -> dict:
    """Готовит граф к отдаче: убирает тяжёлые векторы, помечает узлы/рёбра,
    попавшие в ответ (для подсветки 'пути рассуждения' на фронте)."""
    nodes = []
    for n in graph["nodes"].values():
        nodes.append({
            "id":          n["id"],
            "name":        n["name"],
            "type":        n["type"],
            "description": n["description"],
            "mentions":    n["mentions"],
            "in_answer":   n["id"] in top_ids,   # ← фронт подсветит эти узлы
        })
    edges = []
    for e in graph["edges"]:
        edges.append({
            "from":      e["from"],
            "to":        e["to"],
            "label":     e["label"],
            "in_answer": e["from"] in top_ids or e["to"] in top_ids,
        })
    return {"nodes": nodes, "edges": edges}


# ─── ГЛАВНАЯ ФУНКЦИЯ ──────────────────────────────────────────────────────────

def build_knowledge(text: str, progress=None) -> tuple[int, dict, str, bool]:
    """
    Steps 1-4: chunks, entities, graph with vectors and the global memory.
    This is the expensive part (many model calls), and it depends only on the
    text, so the result is kept and reused for follow-up questions.
    Returns (chunk_count, graph, memory, from_cache). The graph is shared
    between calls and must be treated as read-only.
    """
    key = cache.text_key(text)
    hit = cache.knowledge_cache.get(key)
    if hit is not None:
        chunk_count, graph, memory = hit
        _report(progress, "cached")
        return chunk_count, graph, memory, True

    chunks    = step1_chunk(text)
    _report(progress, "chunks", total=len(chunks))
    extracted = step2_extract_entities(chunks, progress)
    _report(progress, "graph")
    graph     = step3_build_graph_with_vectors(extracted)

    if not graph["nodes"]:
        raise PipelineError("Не удалось извлечь ни одной сущности из текста")

    _report(progress, "memory")
    memory = step4_memory(graph)
    cache.knowledge_cache.put(key, (len(chunks), graph, memory))
    return len(chunks), graph, memory, False


def run_pipeline(text: str, query: str, progress=None) -> dict:
    """
    Полный прогон. Возвращает dict, готовый к json-ответу API.

    Ключи ответа:
      answer      — {answer, summary, key_points}
      schema      — структурная схема (6-10 узлов)
      graph       — {nodes, edges} с флагом in_answer для explainable-подсветки
      explanation — какие именно узлы/рёбра стали "путём" к ответу
      stats       — метаданные прогона (для отладки/питча)

    progress — необязательная функция: получает {"stage": ..., ...} на каждом этапе
    (cached, chunks, extract, graph, memory, retrieve, answer, schema).
    """
    if not text or not text.strip():
        raise PipelineError("Пустой текст для анализа")
    if not query or not query.strip():
        raise PipelineError("Пустой запрос")

    akey = cache.answer_key(text, query)
    ready = cache.answer_cache.get(akey)
    if ready is not None:
        # the very same question about the very same text: nothing to compute
        _report(progress, "cached")
        return {**ready, "query": query, "stats": {**ready["stats"], "cached": "answer"}}

    chunk_count, graph, memory, graph_cached = build_knowledge(text, progress)
    _report(progress, "retrieve")
    top_nodes   = step5_vector_retrieval(graph, query)
    _report(progress, "answer")
    answer_data = step6_generate_answer(memory, top_nodes, query)
    _report(progress, "schema")
    schema      = step6_reason_and_generate(memory, top_nodes, graph, query)

    top_ids = {n["id"] for n in top_nodes}
    # какое намерение вопроса определила система (одинаково для всех top-узлов)
    query_intent = top_nodes[0].get("query_intent") if top_nodes else None
    explanation = {
        "query_intent": query_intent,   # напр. "person" → система бустила такие узлы
        "path_nodes": [
            {"id": n["id"], "name": n["name"], "type": n["type"],
             "similarity": n["similarity"],
             "type_matched": n.get("type_matched", False)}
            for n in top_nodes
        ],
        "path_edges": [
            e for e in graph["edges"]
            if e["from"] in top_ids or e["to"] in top_ids
        ],
    }

    result = {
        "query":       query,
        "answer":      answer_data,
        "schema":      schema,
        "graph":       serialize_graph(graph, top_ids),
        "explanation": explanation,
        "stats": {
            "words":  len(text.split()),
            "chunks": chunk_count,
            "nodes":  len(graph["nodes"]),
            "edges":  len(graph["edges"]),
            "top_k":  len(top_nodes),
            "cached": "graph" if graph_cached else None,
        },
    }
    # a broken schema ("Ошибка парсинга") is not worth remembering
    if not any(item.get("type") == "error" for item in schema if isinstance(item, dict)):
        cache.answer_cache.put(akey, result)
    return result
