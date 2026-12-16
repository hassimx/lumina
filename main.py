"""
Lum / Lumina — FastAPI-обёртка над GraphRAG пайплайном.

Запуск локально:
    uvicorn main:app --reload --port 8000

Эндпоинты:
    GET  /                — health-check (жив ли сервис)
    GET  /api/health      — детальная проверка (задан ли ключ, какие модели)
    POST /api/analyze     — полный прогон пайплайна по тексту + запросу
    POST /api/analyze/stream — то же, но с этапами прогресса по ходу (NDJSON)
    POST /api/extract     — извлечь текст из загруженного PDF (парсинг на бэке)
"""

import io
import logging
import os
import time
from fastapi import FastAPI, HTTPException, Request, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

import cache
import core
import guards
import observability
import streaming

app = FastAPI(
    title="Lum / Lumina API",
    description="GraphRAG backend: текст + вопрос → граф знаний + объяснимый ответ",
    version="1.0.0",
)

# ─── CORS ─────────────────────────────────────────────────────────────────────
# ALLOWED_ORIGINS в env — список доменов фронта через запятую.
# Пример: "https://lumina.uz,https://lum.pages.dev"
# Для локальной разработки по умолчанию открыто всё ("*").
_origins_env = os.environ.get("ALLOWED_ORIGINS", "*")
_allowed_origins = ["*"] if _origins_env.strip() == "*" else [
    o.strip() for o in _origins_env.split(",") if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = observability.logger


@app.middleware("http")
async def request_context(request: Request, call_next):
    """Give every request an id, log one line about it and add safe default headers."""
    rid = observability.request_id(request.headers.get("x-request-id"))
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        log.exception("%s %s %s crashed", rid, request.method, request.url.path)
        raise
    ms = (time.perf_counter() - started) * 1000
    log.log(
        observability.level_for(response.status_code),
        observability.access_line(request.method, request.url.path, response.status_code, ms, rid),
    )
    response.headers["X-Request-ID"] = rid
    for name, value in observability.SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    cache = observability.cache_header(request.url.path)
    if cache:
        response.headers.setdefault("Cache-Control", cache)
    return response


# ─── СХЕМЫ ЗАПРОСА/ОТВЕТА ─────────────────────────────────────────────────────

class AnalyzeRequest(BaseModel):
    text: str = Field(..., min_length=1, description="Текст для анализа")
    query: str = Field(..., min_length=1, description="Вопрос пользователя")


# ─── PDF ──────────────────────────────────────────────────────────────────────
# Лимит на размер загружаемого PDF (в байтах). Парсим PDF на бэке (надёжнее, чем
# в браузере) и отдаём фронту чистый текст, который дальше идёт в /api/analyze.
MAX_PDF_BYTES = int(os.environ.get("MAX_PDF_BYTES", str(15 * 1024 * 1024)))  # 15 МБ


def _rate_limit(limiter: guards.RateLimiter, request: Request) -> None:
    """Raise 429 with Retry-After when this client used up its quota."""
    key = guards.client_key(
        request.headers.get("x-forwarded-for"),
        request.client.host if request.client else None,
    )
    wait = limiter.check(key)
    if wait:
        minutes = max(1, round(wait / 60))
        raise HTTPException(
            status_code=429,
            detail=f"Слишком много запросов. Попробуйте через {minutes} мин.",
            headers={"Retry-After": str(int(wait))},
        )


# ─── ЭНДПОИНТЫ ────────────────────────────────────────────────────────────────

@app.get("/")
def root():
    return {"status": "ok", "service": "lum-api"}


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "gemini_key_set": bool(core.API_KEY),
        "light_model": core.LIGHT_MODEL,
        "power_model": core.POWER_MODEL,
        "chunk_size": core.CHUNK_SIZE,
        "top_k": core.TOP_K,
        "limits": {
            "max_pdf_bytes": MAX_PDF_BYTES,
            "max_text_chars": guards.MAX_TEXT_CHARS,
            "max_pdf_pages": guards.MAX_PDF_PAGES,
            "max_query_chars": guards.MAX_QUERY_CHARS,
            "analyze_per_window": guards.ANALYZE_LIMIT,
            "extract_per_window": guards.EXTRACT_LIMIT,
            "window_sec": guards.RATE_WINDOW_SEC,
        },
        "cache": {
            "ttl_sec": cache.CACHE_TTL_SEC,
            "graphs": cache.knowledge_cache.stats(),
            "answers": cache.answer_cache.stats(),
        },
    }


@app.post("/api/analyze")
def analyze(req: AnalyzeRequest, request: Request):
    """
    Прогоняет текст + вопрос через GraphRAG и возвращает:
      answer, schema, graph (с флагами in_answer), explanation, stats.
    """
    try:
        text, query = guards.validate_analyze_input(req.text, req.query)
    except guards.InputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    _rate_limit(guards.analyze_limiter, request)

    try:
        return core.run_pipeline(text=text, query=query)
    except core.PipelineError as e:
        # Ожидаемые ошибки пайплайна (пустой ввод, нет ключа, Gemini упал) → 400
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        # Непредвиденное → 500, но без утечки внутренних деталей наружу
        log.exception("analyze failed")
        raise HTTPException(status_code=500, detail=f"Внутренняя ошибка: {type(e).__name__}")


@app.post("/api/analyze/stream")
def analyze_stream(req: AnalyzeRequest, request: Request):
    """
    Same input and result as /api/analyze, but the reply is a stream of lines with the
    current stage, so the page can show progress. Input errors and the rate limit are
    answered before the stream starts, with the usual status codes.
    """
    try:
        text, query = guards.validate_analyze_input(req.text, req.query)
    except guards.InputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    _rate_limit(guards.analyze_limiter, request)

    return StreamingResponse(
        streaming.stream_pipeline(text, query),
        media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no"},
    )


@app.post("/api/extract")
async def extract_pdf(request: Request, file: UploadFile = File(...)):
    """
    Принимает PDF, возвращает извлечённый текст: {text, chars, pages}.
    Парсинг на бэке надёжнее браузерного; фронт затем шлёт text в /api/analyze.
    """
    filename = (file.filename or "").lower()
    is_pdf = filename.endswith(".pdf") or file.content_type == "application/pdf"
    if not is_pdf:
        raise HTTPException(status_code=400, detail="Ожидается PDF-файл (.pdf).")

    _rate_limit(guards.extract_limiter, request)

    # read one byte more than the limit, so an oversized file is detected
    # without loading the whole upload into memory
    raw = await file.read(MAX_PDF_BYTES + 1)
    if not raw:
        raise HTTPException(status_code=400, detail="Пустой файл.")
    if len(raw) > MAX_PDF_BYTES:
        mb = MAX_PDF_BYTES // (1024 * 1024)
        raise HTTPException(status_code=400, detail=f"Файл слишком большой (макс. {mb} МБ).")

    if not guards.looks_like_pdf(raw):
        raise HTTPException(status_code=400, detail="Файл не похож на PDF (повреждён или переименован).")

    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw))
        # PDF с пустым паролем — пробуем открыть; иначе честно сообщаем.
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                raise HTTPException(status_code=400, detail="PDF защищён паролем — снимите защиту.")
        pages = len(reader.pages)
        guards.check_pdf_pages(pages)
        parts = []
        total = 0
        for page in reader.pages:
            chunk = page.extract_text() or ""
            if chunk.strip():
                parts.append(chunk)
                total += len(chunk)
                guards.check_extracted_size(total)
        text = guards.clean_text("\n\n".join(parts))
    except HTTPException:
        raise
    except guards.InputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Не удалось разобрать PDF: {type(e).__name__}")

    if not text:
        raise HTTPException(
            status_code=400,
            detail="Из PDF не удалось извлечь текст — вероятно, это скан без текстового слоя (нужен OCR).",
        )

    return {"text": text, "chars": len(text), "pages": pages}
