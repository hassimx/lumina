"""Progress stream for a long analysis: one JSON object per line (NDJSON).

The pipeline runs in a worker thread and reports its stages through a queue, so the page can
show what is happening instead of one spinner. No framework imports, so it is easy to test.

Lines look like:
    {"event": "progress", "stage": "extract", "done": 2, "total": 7}
    {"event": "result", "data": {...}}
    {"event": "error", "status": 400, "detail": "..."}
"""
import json
import queue
import threading
from typing import Callable, Iterator

import core

_DONE = object()


def encode(event: dict) -> bytes:
    return (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")


def stream_pipeline(text: str, query: str, run: Callable | None = None) -> Iterator[bytes]:
    """Run the pipeline and yield encoded event lines until the result or an error."""
    run = run or core.run_pipeline
    events: queue.Queue = queue.Queue()

    def work() -> None:
        try:
            result = run(text=text, query=query, progress=lambda info: events.put({"event": "progress", **info}))
            events.put({"event": "result", "data": result})
        except core.PipelineError as e:
            events.put({"event": "error", "status": 400, "detail": str(e)})
        except Exception as e:  # unexpected: only the error type goes out, as in /api/analyze
            events.put({"event": "error", "status": 500, "detail": f"Внутренняя ошибка: {type(e).__name__}"})
        finally:
            events.put(_DONE)

    threading.Thread(target=work, daemon=True).start()
    while True:
        item = events.get()
        if item is _DONE:
            return
        yield encode(item)
