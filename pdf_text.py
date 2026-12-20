"""
Reads the text out of an uploaded PDF. No web framework imports, and pypdf is
imported on first use, so the logic can be tested with a fake reader.

Parsing a big book takes seconds of pure CPU work. `main.py` runs `read_pdf` in a
worker thread, so one upload does not freeze every other request.
"""

import io
from dataclasses import dataclass
from typing import Callable

import guards


@dataclass(frozen=True)
class PdfText:
    text: str
    pages: int
    skipped_pages: int = 0


def _open_reader(raw: bytes):
    from pypdf import PdfReader

    return PdfReader(io.BytesIO(raw))


def read_pdf(raw: bytes, open_reader: Callable[[bytes], object] = _open_reader) -> PdfText:
    """Return the cleaned text of a PDF or raise guards.InputError with a readable reason.

    A page that cannot be read is skipped and counted, one broken page should not
    throw away a whole book. If nothing at all could be read, the error says so.
    """
    try:
        reader = open_reader(raw)
        if reader.is_encrypted:
            # many files are "encrypted" with an empty user password, try that first
            try:
                opened = reader.decrypt("")
            except Exception:
                opened = 0
            if not opened:
                raise guards.InputError("PDF защищён паролем — снимите защиту.")

        pages = len(reader.pages)
        guards.check_pdf_pages(pages)

        parts: list[str] = []
        total = 0
        skipped = 0
        for page in reader.pages:
            try:
                chunk = page.extract_text() or ""
            except Exception:
                skipped += 1
                continue
            if chunk.strip():
                parts.append(chunk)
                total += len(chunk)
                guards.check_extracted_size(total)
    except guards.InputError:
        raise
    except Exception as e:
        raise guards.InputError(f"Не удалось разобрать PDF: {type(e).__name__}")

    text = guards.clean_text("\n\n".join(parts))
    if not text:
        if skipped and skipped == pages:
            raise guards.InputError("Не удалось разобрать PDF: ни одну страницу не получилось прочитать.")
        raise guards.InputError(
            "Из PDF не удалось извлечь текст — вероятно, это скан без текстового слоя (нужен OCR)."
        )
    return PdfText(text=text, pages=pages, skipped_pages=skipped)
