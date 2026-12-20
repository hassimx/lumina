"""Tests for pdf_text.py: reading a PDF with a fake reader, no pypdf needed."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import guards  # noqa: E402
import pdf_text  # noqa: E402


class FakePage:
    def __init__(self, text=None, fail=False):
        self._text = text
        self._fail = fail

    def extract_text(self):
        if self._fail:
            raise RuntimeError("bad page")
        return self._text


class FakeReader:
    def __init__(self, pages, encrypted=False, decrypt_result=1, decrypt_raises=False):
        self.pages = pages
        self.is_encrypted = encrypted
        self._decrypt_result = decrypt_result
        self._decrypt_raises = decrypt_raises
        self.tried_passwords = []

    def decrypt(self, password):
        self.tried_passwords.append(password)
        if self._decrypt_raises:
            raise ValueError("nope")
        return self._decrypt_result


def read(reader):
    return pdf_text.read_pdf(b"%PDF-1.7", open_reader=lambda raw: reader)


def test_joins_pages_and_cleans_text():
    out = read(FakeReader([FakePage("First\x00 page"), FakePage("Second page")]))
    assert out.text == "First page\n\nSecond page"
    assert out.pages == 2
    assert out.skipped_pages == 0


def test_empty_pages_are_ignored():
    out = read(FakeReader([FakePage("  "), FakePage(None), FakePage("Real text")]))
    assert out.text == "Real text"
    assert out.pages == 3


def test_broken_page_is_skipped_and_counted():
    out = read(FakeReader([FakePage("Good"), FakePage(fail=True), FakePage("Also good")]))
    assert out.text == "Good\n\nAlso good"
    assert out.skipped_pages == 1


def test_all_pages_broken_gives_a_parse_error():
    with pytest.raises(guards.InputError, match="Не удалось разобрать PDF"):
        read(FakeReader([FakePage(fail=True), FakePage(fail=True)]))


def test_scan_without_text_layer_mentions_ocr():
    with pytest.raises(guards.InputError, match="OCR"):
        read(FakeReader([FakePage(""), FakePage("   ")]))


def test_empty_password_pdf_is_opened():
    reader = FakeReader([FakePage("Open")], encrypted=True, decrypt_result=1)
    assert read(reader).text == "Open"
    assert reader.tried_passwords == [""]


def test_pdf_that_needs_a_password_is_refused():
    # pypdf answers 0 (NOT_DECRYPTED) instead of raising when the password is wrong
    with pytest.raises(guards.InputError, match="паролем"):
        read(FakeReader([FakePage("Secret")], encrypted=True, decrypt_result=0))


def test_decrypt_error_is_reported_as_password_problem():
    with pytest.raises(guards.InputError, match="паролем"):
        read(FakeReader([FakePage("Secret")], encrypted=True, decrypt_raises=True))


def test_too_many_pages_is_refused_before_reading(monkeypatch):
    monkeypatch.setattr(guards, "MAX_PDF_PAGES", 2)
    pages = [FakePage("x"), FakePage("y"), FakePage("z")]
    with pytest.raises(guards.InputError, match="слишком много страниц"):
        read(FakeReader(pages))


def test_text_limit_stops_reading_early(monkeypatch):
    monkeypatch.setattr(guards, "MAX_TEXT_CHARS", 10)
    seen = []

    class CountingPage(FakePage):
        def extract_text(self):
            seen.append(1)
            return "twelve chars"

    with pytest.raises(guards.InputError, match="слишком много"):
        read(FakeReader([CountingPage(), CountingPage(), CountingPage()]))
    assert len(seen) == 1


def test_unreadable_file_becomes_a_readable_error():
    def broken(raw):
        raise OSError("garbage")

    with pytest.raises(guards.InputError, match="Не удалось разобрать PDF: OSError"):
        pdf_text.read_pdf(b"%PDF-broken", open_reader=broken)
