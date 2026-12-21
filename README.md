# Lumina

Lumina turns a text or a book (PDF/TXT) into an interactive knowledge graph and a short
explained answer to your question. It is built for students who need to see how the ideas
of a chapter connect instead of rereading it.

Лумина превращает текст или книгу (PDF/TXT) в интерактивный граф знаний и объяснённый
ответ на вопрос: видно, через какие понятия модель пришла к выводу.

Group project, built for the IMPACT Pitch Day. The backend and the landing page are by
[@hassimx](https://github.com/hassimx).

## Screenshots

Taken from the pages in this repository at 1440 px and 390 px wide. The workspace shows the
ready-made example that ships with the page, not a live run, so no server is needed to see it.

| Landing | Workspace with the example |
| --- | --- |
| ![Landing page on desktop](docs/landing-desktop.png) | ![Workspace on desktop with the example graph](docs/workspace-desktop.png) |
| ![Landing page on a phone](docs/landing-mobile.png) | ![Workspace on a phone](docs/workspace-mobile.png) |

## How it works

```
text ─▶ chunks ─▶ entities + relations ─▶ graph with vectors ─▶ global memory
                                                              │
question ─▶ vector search (top-K, type-aware) ◀───────────────┘
        └─▶ answer + schema + highlighted reasoning path
```

1. The text is split into chunks of `CHUNK_SIZE` words.
2. A light language model extracts entities and relations from every chunk.
3. Entities become graph nodes. Each node gets a hash-based vector merged with the
   vectors of its neighbours, so no external embedding service is needed.
4. A short global memory of the whole document is written.
5. The question is matched against the graph: cosine similarity, a bonus for often
   mentioned nodes and a bonus for nodes whose type fits the question
   ("who" → person, "how does it work" → method, "what is" → term, "why" → concept).
6. A stronger model writes the answer and a schema from the top nodes. Nodes and edges
   used for the answer are flagged with `in_answer`, so the frontend can highlight the path.

## Repository

| File | What it is |
| --- | --- |
| `main.py` | FastAPI app: routes, CORS, request context |
| `core.py` | The pipeline described above |
| `index.html` | Landing page: intro screen with an animated scheme, then the form and the live graph |
| `app.html` | Workspace: upload a book, ask a question, explore the graph |
| `passkey_test.py` | Manual quality check: hides a fact in a long text and checks it is found |
| `tests/` | Unit tests for the pipeline logic and page checks (meta tags, fonts), no network needed |
| `guards.py` | Input limits, PDF check and the rate limiter, no framework imports |
| `observability.py` | Request ids, access log line and default security headers, no framework imports |
| `pdf_text.py` | Reads the text out of a PDF (password check, page and size limits, skips unreadable pages), no framework imports |
| `streaming.py` | Runs the pipeline in a worker thread and turns its stages into stream lines |
| `llm_json.py` | Reads and checks the JSON a language model returns, no framework imports |
| `settings.py` | Reads numbers from environment variables; a malformed or out-of-range value falls back to the default with a warning instead of stopping the service |
| `cache.py` | In-memory LRU cache with a time limit for graphs and answers |
| `render.yaml` | Deploy config for Render |
| `.env.example` | All environment variables with defaults |

## Reading model replies

A language model does not always answer with clean JSON: it adds a sentence around it, wraps it in a code fence or
leaves a field out. `llm_json.py` finds the first complete JSON object or array in the reply (brackets inside strings
are respected) and then checks the shape: entities without an id or a name are dropped, relations that point to
nothing are dropped, unknown types become `concept`, lists are cut to their limits. If a reply cannot be used, the
pipeline asks the model once more with a short reminder. A chunk that stays unreadable is skipped, a broken schema is
reported as a short note instead of raw model text, and an answer that never became JSON is shown as plain text.
`tests/test_llm_json.py` and `tests/test_core.py` cover these cases.

## Logging and headers

Every API request gets an id (a safe `X-Request-ID` from the client is kept, otherwise a new one is made) that is
returned in the response header and written to the log together with method, path, status and time. Query strings,
bodies and uploaded text are never logged. Unexpected errors are logged with a stack trace, while the client still
gets only the error type. API responses carry `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`,
`X-Frame-Options: DENY` and a strict `Referrer-Policy`.

## Landing intro

The first visit opens an intro screen: headline, a short looping scheme (text lines grow into a graph and the
path to the answer lights up), three steps and the real limits. "Показать на примере" closes it and runs the
built-in example, "Разобрать свой текст" moves focus to the form. The page behind it is `inert` while the intro
is open, the animation is pure CSS and stops under `prefers-reduced-motion`. The intro is shown once per browser
session (`sessionStorage`). The limits printed there are checked against the backend defaults in `tests/test_pages.py`.

## Interface languages

The landing page speaks Russian and English. The RU/EN button in the intro and in the header switches the whole
interface: texts, form hints, loading steps, errors, the page title and the share tags. The choice is kept in
`localStorage` (`lumina_lang`); on the first visit a browser set to English, Japanese or another non-Russian
language opens the English version, everything else opens Russian.

Russian stays in the markup itself, English lives in one dictionary in the page script and is applied through
`data-i18n` attributes, so the page still reads fine without JavaScript. The built-in example exists in both
languages (the text, the question, the graph and the answer), and switching language while it is on screen swaps it.
For your own text the backend writes the answer and the scheme in the language of the question (mostly Cyrillic means
Russian, anything else English, see `answer_language` in `core.py`), while node names follow the language of the text.
Error messages that come from the server are shown as the server wrote them.
`tests/test_i18n.py` checks that every marked element has an English string and that both examples describe the same graph.

The workspace page (`app.html`) uses the same mechanism and the same `lumina_lang` key, so the choice carries over from
the landing page. The RU/EN button sits in the top bar and on the sign-in screen. The built-in photosynthesis example
exists in both languages, and switching language while it is open redraws it. The first question sent after an upload
is asked in the interface language, so the backend answers in it too. `tests/test_app_i18n.py` runs the same checks
for this page.

## Workspace extras

- **Built-in example.** The empty workspace has a "готовый пример" button that draws a small
  graph about photosynthesis from data stored in `app.html`, so a new visitor sees the result
  without spending a request. Questions are disabled in the example.
- **Export.** "Скачать PNG" saves the current graph as an image, "Весь граф" fits it to the screen.
- **PDF.** The "PDF" button opens the browser print dialog with a print layout: the graph as a picture on top,
  then the dialog (questions and answers) in black on white. Choose "Save as PDF" in the dialog. No server work is
  involved, the picture comes from the graph canvas in the browser.
- **Notes.** "Конспект" saves the question, the answer, the key points, the concepts (answer nodes first)
  and the links as a Markdown file, in the interface language. It is built in the browser by `buildNotes`
  in `app.html`, capped at 40 concepts and 40 links, and tested in Node (`tests/test_notes.py`).
- **Share link.** The "Поделиться" button copies a link with the graph and the answer packed into the
  URL hash (gzip + base64url, up to 8 000 characters). The source text is not included, so whoever
  opens the link sees the graph read-only and cannot ask questions. Everything that arrives through
  a link is validated and trimmed in the browser before it is drawn. `tests/test_share_link.py`
  runs that code in Node.
- **Node details and collapsing.** A click on a node opens a panel with its type, description, number of
  mentions and a list of connections (each one jumps to the neighbour). "Свернуть ветку" (or a double click)
  hides everything that would be cut off from the main part of the graph if that node were removed, or just
  the dead-end neighbours when nothing is cut off; "Развернуть ветку" brings it back. `Esc` closes the panel.
  The branch logic is plain JavaScript inside `app.html` and is tested in Node (`tests/test_branch.py`).
- **Recent sources.** The last six analysed texts (up to 150 000 characters each) are kept in the
  browser's `localStorage` together with the last graph and answer. The "Недавние источники" list in
  the upload dialog reopens one without a request; the cross button forgets it. Nothing is sent
  anywhere and nothing is shared between browsers.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env       # put your key into GEMINI_API_KEY
export $(grep -v '^#' .env | xargs)
uvicorn main:app --reload --port 8000
```

Open `index.html` or `app.html` in a browser. On localhost they talk to
`http://localhost:8000`, on any other host to the deployed service. The workspace
can be pointed elsewhere with `window.LUM_API_BASE`.

Tests:

```bash
pip install pytest requests
python -m pytest
```

## API

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/` | Liveness check |
| GET | `/api/health` | Is the key set, which models and settings are used |
| POST | `/api/analyze` | `{ "text": "...", "query": "..." }` → answer, schema, graph, explanation, stats |
| POST | `/api/analyze/stream` | Same input and result, but the reply is a stream of lines with the current stage |
| POST | `/api/extract` | Multipart PDF upload → `{ "text", "chars", "pages", "skipped_pages" }` |

Response of `/api/analyze`:

```json
{
  "answer": { "answer": "...", "summary": "...", "key_points": ["..."] },
  "schema": [ { "type": "concept", "title": "...", "description": "...", "connections": ["..."] } ],
  "graph": {
    "nodes": [ { "id": "", "name": "", "type": "", "description": "", "mentions": 1, "in_answer": true } ],
    "edges": [ { "from": "", "to": "", "label": "", "in_answer": true } ]
  },
  "explanation": { "query_intent": "term", "path_nodes": [], "path_edges": [] },
  "stats": { "words": 0, "chunks": 0, "nodes": 0, "edges": 0, "top_k": 3 }
}
```

Errors come back as `{ "detail": "..." }` with a readable message: `400` for bad input
(empty text, file that is not a PDF, too large), `429` with a `Retry-After` header when a
client sends too many requests, `500` for anything unexpected.

Vectors are never sent to the browser, they are heavy and the frontend does not need them.

### PDF upload

`/api/extract` checks the file name, the `%PDF-` marker and the size, then hands the bytes to `pdf_text.read_pdf` in a
worker thread, so reading a long book does not block other requests. A PDF locked with an empty password is opened, one
that needs a real password is refused with a clear message. A page that cannot be read is skipped and counted in
`skipped_pages` instead of failing the whole file; if no page gives any text the answer explains that the file is
probably a scan and needs OCR. `tests/test_pdf_text.py` covers these cases with a fake reader.

### Progress stream

A large text means many model calls, so a single spinner feels like a hang. `/api/analyze/stream` answers with
newline-delimited JSON (`application/x-ndjson`), one object per line:

```
{"event": "progress", "stage": "chunks", "total": 7}
{"event": "progress", "stage": "extract", "done": 2, "total": 7}
{"event": "progress", "stage": "graph"}
...
{"event": "result", "data": { ...same as /api/analyze... }}
```

Stages are `cached`, `chunks`, `extract`, `graph`, `memory`, `retrieve`, `answer`, `schema`. A failure arrives as
`{"event": "error", "status": 400, "detail": "..."}`. Input errors and the rate limit are answered before the stream
starts, with the usual status codes. The workspace page shows the stage text and a thin bar while chunks are
processed, and falls back to `/api/analyze` if the stream address is missing. The code is in `streaming.py`.

## Configuration

Everything is read from environment variables, see `.env.example`. The API key lives only
in `GEMINI_API_KEY` and is never committed.

| Variable | Default | Meaning |
| --- | --- | --- |
| `GEMINI_API_KEY` | none | Key for the language model API |
| `ALLOWED_ORIGINS` | `*` | Frontend origins for CORS, comma separated |
| `LIGHT_MODEL` / `POWER_MODEL` | see file | Model for extraction / for the final answer |
| `LIGHT_FALLBACKS` / `POWER_FALLBACKS` | see file | Models tried in order if the main one fails |
| `CHUNK_SIZE` | 300 | Words per chunk |
| `TOP_K` | 3 | Nodes used for the answer |
| `CHUNK_DELAY` | 0.5 | Pause in seconds between model calls |
| `TYPE_BOOST` | 0.25 | Bonus for nodes of the type the question asks for, 0 turns it off |
| `MAX_PDF_BYTES` | 15 MB | Upload limit |
| `MAX_PDF_PAGES` | 400 | Most pages read from one PDF, a longer file is refused before extraction |
| `MAX_TEXT_CHARS` | 600000 | Longest text accepted by `/api/analyze` |
| `MAX_QUERY_CHARS` | 500 | Longest question |
| `ANALYZE_LIMIT` / `EXTRACT_LIMIT` | 6 / 12 | Requests per client per window |
| `RATE_WINDOW_SEC` | 600 | Length of the rate limit window |
| `TRUSTED_PROXY_HOPS` | 0 | Proxies in front of the service that add to `X-Forwarded-For`. 0 uses the first entry (which a client can fake), N uses the entry N places from the right |
| `CACHE_TTL_SEC` | 3600 | How long a cached graph or answer is kept |
| `KNOWLEDGE_CACHE_SIZE` / `ANSWER_CACHE_SIZE` | 8 / 64 | Number of graphs / answers kept in memory |

## Deploy

`render.yaml` describes the web service for Render. Set `GEMINI_API_KEY` and
`ALLOWED_ORIGINS` in the Render dashboard. On the free plan the service sleeps after
inactivity and the first request takes 30-50 seconds, so warm it up before a demo.

## Caching

Building the graph is the slow part: one model call per chunk of text. It depends only on
the text, so the graph and the global memory are kept in memory (keyed by a hash of the
text with whitespace collapsed). A second question about the same text skips straight to
the search and the answer. The exact same question about the same text is returned
immediately. `stats.cached` in the response says what was reused: `"graph"`, `"answer"`
or `null`. Entries expire after `CACHE_TTL_SEC`, and `/api/health` shows hits and misses.

## Limitations

- Behind a proxy the limiter trusts the first `X-Forwarded-For` entry unless `TRUSTED_PROXY_HOPS`
  is set, so set it once you know how many proxies sit in front of the service.
- The rate limiter and the cache live in memory, so they reset on restart and each instance
  counts separately. Fine for one small service, not for a cluster.
- A document goes through several sequential model calls, so an answer takes roughly
  10-40 seconds.
- Scanned PDFs without a text layer are rejected, there is no OCR yet.
- Vectors are a simple hash-based bag of characters, good enough for matching names and
  short descriptions, not a replacement for real embeddings.
- `passkey_test.py` calls the model API for real and is a manual tool, not a CI test.
