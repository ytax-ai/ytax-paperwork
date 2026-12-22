# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Reading a page's words: OCR where there is no text layer, and a plain answer when OCR is not
installed. Synthetic pages only."""
from __future__ import annotations

import builtins

import pytest

from ytax_paperwork import words
from ytax_paperwork.words import OcrUnavailable, pdf_pages, words_from_ocr

from test_redact import make_pdf


def _missing(monkeypatch, name):
    real = builtins.__import__

    def blocked(module, *args, **kw):
        if module == name or module.startswith(name + "."):
            raise ImportError(f"No module named {name!r}")
        return real(module, *args, **kw)
    monkeypatch.setattr(builtins, "__import__", blocked)


def test_an_ocr_line_with_no_text_gives_no_word():
    raw = words_from_ocr([[(10, 10), (90, 10), (90, 30), (10, 30)]] * 2, ["  ", "Jordan Sample"], 100, 100, 72, 72)
    assert [w["text"] for w in raw] == ["Jordan", "Sample"]


def test_always_reads_every_page_by_ocr(tmp_path):
    make_pdf(tmp_path / "w2.pdf")

    class Result:
        boxes = [[(40, 50), (300, 50), (300, 70), (40, 70)]]
        txts = ["Read By OCR"]
    [p] = pdf_pages(tmp_path / "w2.pdf", ocr="always", engine=lambda image: Result())
    assert p.source == "OCR" and [w.text for w in p.words] == ["Read", "By", "OCR"]


def test_without_rapidocr_or_the_page_renderer_ocr_is_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(words, "_ENGINE", None)
    _missing(monkeypatch, "rapidocr")
    with pytest.raises(OcrUnavailable, match="rapidocr"):
        words._engine()
    make_pdf(tmp_path / "w2.pdf")
    _missing(monkeypatch, "pypdfium2")
    with pytest.raises(OcrUnavailable, match="page render"):
        pdf_pages(tmp_path / "w2.pdf", ocr="always", engine=lambda image: None)


def test_pages_are_read_one_at_a_time_and_each_parsed_page_is_let_go(tmp_path, monkeypatch):
    """2026-11-05: reading a made-up 750-page return held 15.8 GB, pdfplumber keeping every page
    it had parsed. Each page is closed once its words are taken, and a step that looks at one
    page at a time reads them one by one."""
    import pdfplumber.page
    import pymupdf
    from PIL import Image
    doc = pymupdf.open()
    for n in range(3):
        doc.new_page().insert_text((40, 60), f"Page {n + 1} Casey Example", fontsize=9)
    doc.save(tmp_path / "three.pdf")
    closed = []
    real = pdfplumber.page.Page.close
    monkeypatch.setattr(pdfplumber.page.Page, "close", lambda self: (closed.append(self.page_number), real(self))[1])
    pages = words.iter_pages(tmp_path / "three.pdf")
    first = next(pages)
    assert (first.index, closed) == (0, [1])                  # one page read, and let go
    assert [p.index for p in pages] == [1, 2] and closed[:3] == [1, 2, 3]   # then again as the file closes
    assert words.page_count(tmp_path / "three.pdf") == 3
    make_pdf(tmp_path / "one.pdf")
    assert [p.index for p in words.read_pages(tmp_path / "one.pdf")] == [0]
    Image.new("RGB", (40, 40), "white").save(tmp_path / "photo.png")
    assert words.page_count(tmp_path / "photo.png") == 1


def test_an_ocr_amount_drawn_a_little_higher_than_its_caption_is_on_the_caption_line():
    # OCR drew `$45.00`'s box 2.4 points above its caption's: the same printed line all the same
    caption = dict(x0=46, x1=150, top=115.0, bottom=128.4, text="Interest", size=0.0)
    amount = dict(x0=446, x1=490, top=112.2, bottom=126.4, text="$45.00", size=0.0)
    below = dict(x0=46, x1=100, top=137.4, bottom=150.1, text="Taxes", size=0.0)
    lines = {w.text: w.line_no for w in words.group_lines([caption, amount, below], ocr=True)}
    assert lines["$45.00"] == lines["Interest"] != lines["Taxes"]
    # a text layer keeps its own rule: centres more than LINE_TOLERANCE apart are two lines
    lines = {w.text: w.line_no for w in words.group_lines([caption, amount])}
    assert lines["$45.00"] != lines["Interest"]
    # a word with no height is never on another's line by sharing
    flat = dict(caption, top=128.4, bottom=128.4, text="flat")
    lines = {w.text: w.line_no for w in words.group_lines([amount, flat], ocr=True)}
    assert lines["$45.00"] != lines["flat"]
