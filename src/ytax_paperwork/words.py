# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""A page's words with their boxes: from the PDF's text layer when it has one, else read by OCR.

The geometry is a text layer's (points, top-down; one line per run
of words whose vertical centres sit within `LINE_TOLERANCE` of the word before), so what the
layout step writes from an OCR'd page and from a text layer is laid out by the same rules.

OCR is RapidOCR (PP-OCR models on ONNX Runtime; the models ship inside the `rapidocr` package, so
nothing is downloaded). It is imported only when a page needs it.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

LINE_TOLERANCE = 2.0
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")


@dataclass(frozen=True)
class Word:
    x0: float
    top: float
    x1: float
    bottom: float
    text: str
    size: float
    line_no: int
    # an OCR word's box in the picture as it is, before a tilted scan is levelled (x0, top, x1,
    # bottom): where its ink is, so a redaction paints the picture there
    ink: tuple[float, float, float, float] | None = None
    # which run of text of the OCR's own the word was read in: a page's lines are put together from
    # these by height, and two printed close together can land on one line, their words mixed
    piece: int | None = None


@dataclass
class Page:
    index: int
    width: float
    height: float
    words: list[Word]
    source: str          # "text layer" or "OCR"


class OcrUnavailable(RuntimeError):
    """RapidOCR or the page renderer is not importable here."""


DAMAGED = ("This installation of ytax-paperwork is damaged: a file it reads scans with is missing or has "
           "changed. Install ytax-paperwork again.")


class OcrDamaged(Exception):
    """A file of the OCR installed here is missing or not the one published. Not an `OcrUnavailable`,
    nor a RuntimeError: a page is never taken for one with nothing to read because of it."""


# On an OCR'd page a word whose box shares this much of its height with the word before it is on
# the same printed line, however far apart their centres: OCR draws a figure's box (its `$`, its
# digits) a few points higher or lower than the caption's beside it.
SAME_LINE_SHARE = 0.6


def _same_line(a: dict, b: dict) -> bool:
    shared = min(a["bottom"], b["bottom"]) - max(a["top"], b["top"])
    shortest = min(a["bottom"] - a["top"], b["bottom"] - b["top"])
    return shortest > 0 and shared >= SAME_LINE_SHARE * shortest


def group_lines(raw: list[dict], ocr: bool = False) -> list[Word]:
    """Raw word dicts -> words with a line number, by vertical centre, the anchor moving with
    every word (so one printed caption whose words drift a little is never split in two).

    `ocr`: also on the same line, a word whose box shares most of its height with the word before
    it (`SAME_LINE_SHARE`). Measured on a made-up statement photographed: each amount's box sat
    2.4 points above its caption's, so each amount became a line of its own ABOVE its caption,
    and was written under the caption of the row before — every figure one box up."""
    ordered = sorted(raw, key=lambda w: ((w["top"] + w["bottom"]) / 2, w["x0"]))
    words: list[Word] = []
    line_no, current, before = -1, None, None
    for w in ordered:
        mid = (w["top"] + w["bottom"]) / 2
        if current is None or (abs(mid - current) > LINE_TOLERANCE
                               and not (ocr and _same_line(before, w))):
            line_no += 1
        current, before = mid, w
        words.append(Word(float(w["x0"]), float(w["top"]), float(w["x1"]), float(w["bottom"]),
                          str(w["text"]), float(w.get("size") or 0.0), line_no, w.get("ink"), w.get("piece")))
    return words


# --- OCR text clean-up -----------------------------------------------------------------------
# What PP-OCR does to a form's printed line that the box geometry cannot undo by itself: a box
# number's letter split off (`1 a` for `1a`), a number glued to its caption (`1Wages`), a bullet or
# a form name glued to the next word, `(line` / `(box` glued to the word before it.
_JOIN_SPLIT_LETTER_RE = re.compile(r"^(\d{1,2}) ([a-f])(?=\s|[A-Z])")
_SPLIT_GLUED_NUMBER_RE = re.compile(r"^(\d{1,2}[a-f]?+)(?=[A-Za-z])")
_SPLIT_GLUED_SEPARATOR_RE = re.compile(r"(?<=[A-Za-z)])([·•])")
_SPLIT_GLUED_FORM_RE = re.compile(r"\b(1099-[A-Z]{1,4}|1098(?:-[A-Z]{1,2})?|W-2G?)(?=[A-Z][a-z])")
_SPLIT_GLUED_REFERENCE_RE = re.compile(r"(?<=[A-Za-z])(\((?:line|box))", re.IGNORECASE)


def normalise_line(text: str) -> str:
    text = _JOIN_SPLIT_LETTER_RE.sub(r"\1\2", text)
    text = _SPLIT_GLUED_NUMBER_RE.sub(r"\1 ", text)
    text = _SPLIT_GLUED_SEPARATOR_RE.sub(r" \1", text)
    text = _SPLIT_GLUED_REFERENCE_RE.sub(r" \1", text)
    text = _SPLIT_GLUED_FORM_RE.sub(r"\1 ", text)
    return text


def _deskew(boxes: Any, cx: float, cy: float):
    """The rotation that levels a tilted scan: the median slope of the top edges of the long text
    boxes (corners run top-left, top-right, bottom-right, bottom-left). Under a tenth of a degree,
    or with fewer than three boxes to say, nothing is turned."""
    slopes = []
    for box in boxes:
        (x0, y0), (x1, y1) = box[0], box[1]
        height = abs(box[3][1] - box[0][1]) or 1.0
        if x1 - x0 > 3 * height:
            slopes.append(math.atan2(y1 - y0, x1 - x0))
    angle = statistics.median(slopes) if len(slopes) >= 3 else 0.0
    if abs(math.degrees(angle)) < 0.1:
        return lambda pt: (pt[0], pt[1])
    cos, sin = math.cos(-angle), math.sin(-angle)
    return lambda pt: (cx + (pt[0] - cx) * cos - (pt[1] - cy) * sin,
                       cy + (pt[0] - cx) * sin + (pt[1] - cy) * cos)


def words_from_ocr(boxes: Any, texts: Any, img_w: int, img_h: int,
                   w_pt: float, h_pt: float) -> list[dict]:
    """OCR line boxes (pixel corners) -> raw word dicts in points. RapidOCR returns one box per
    recognised line; each is split on whitespace and its width shared out by character count.
    Each word also keeps `ink`: its share of the line's box before the page is levelled."""
    sx, sy = w_pt / img_w, h_pt / img_h
    turn = _deskew(boxes, img_w / 2, img_h / 2)
    raw: list[dict] = []
    for piece, (corners, text) in enumerate(zip(boxes, texts)):
        box = [turn(pt) for pt in corners]
        xs = [pt[0] for pt in box]
        ys = [pt[1] for pt in box]
        x0, x1 = min(xs) * sx, max(xs) * sx
        top, bottom = min(ys) * sy, max(ys) * sy
        parts = normalise_line(str(text).strip()).split()
        if not parts:
            continue
        total = sum(len(p) for p in parts) + (len(parts) - 1)
        cur = x0
        for part in parts:
            width = (x1 - x0) * (len(part) + 0.5) / max(total, 1)
            end = min(cur + width, x1)
            raw.append(dict(x0=cur, x1=end, top=top, bottom=bottom, text=part, piece=piece,
                            size=(bottom - top) * 0.8,
                            ink=_ink(corners, (cur - x0) / ((x1 - x0) or 1), (end - x0) / ((x1 - x0) or 1),
                                     sx, sy)))
            cur += width + (x1 - x0) / max(total, 1) * 0.5
    return raw


def _ink(corners: Any, f0: float, f1: float, sx: float, sy: float) -> tuple[float, float, float, float]:
    """The part of an OCR line box (corners top-left, top-right, bottom-right, bottom-left)
    from `f0` to `f1` of its length, as an upright box in points."""
    (ax, ay), (bx, by), (cx, cy), (dx, dy) = [(float(p[0]), float(p[1])) for p in corners]
    pts = []
    for f in (f0, f1):
        pts += [(ax + (bx - ax) * f, ay + (by - ay) * f), (dx + (cx - dx) * f, dy + (cy - dy) * f)]
    return (min(p[0] for p in pts) * sx, min(p[1] for p in pts) * sy,
            max(p[0] for p in pts) * sx, max(p[1] for p in pts) * sy)


def _only_what_is_installed(wanted: Any) -> None:
    """In place of rapidocr's `DownloadFile.run`, which it calls before it loads each of its files and
    which fetches one that is missing or not its published bytes from the internet: the same check,
    and the damage said instead of a connection (seen 2026-12-21)."""
    path = Path(wanted.save_path)
    if (not path.is_file() or not wanted.sha256
            or hashlib.sha256(path.read_bytes()).hexdigest() != wanted.sha256.lower()):
        raise OcrDamaged(DAMAGED)


def _load_engine() -> Any:
    """rapidocr on the models installed with it: nothing sent, nothing fetched."""
    try:
        # read once, when the runtime is first loaded; it reports to its maker without it
        os.environ["ORT_DISABLE_TELEMETRY"] = "1"
        import onnxruntime
        onnxruntime.disable_telemetry_events()    # its maker documents this one for Windows
        from rapidocr import RapidOCR
        from rapidocr.utils.download_file import DownloadFile
    except ImportError as exc:
        raise OcrUnavailable(f"rapidocr not importable: {exc}") from exc
    DownloadFile.run = staticmethod(_only_what_is_installed)
    try:
        return RapidOCR()
    except OSError as exc:                       # its settings or its models folder are not there
        raise OcrDamaged(DAMAGED) from exc


_ENGINE = None


def _engine():
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = _load_engine()
    return _ENGINE


def ocr_image(image, w_pt: float, h_pt: float, engine: Any = None) -> list[Word]:
    """A PIL image of a page, `w_pt` x `h_pt` points, read by OCR."""
    result = (engine or _engine())(image.convert("RGB"))
    boxes = result.boxes if result.boxes is not None else []
    texts = result.txts if result.boxes is not None else []
    return group_lines(words_from_ocr(boxes, texts, image.width, image.height, w_pt, h_pt), ocr=True)


def pdf_pages(path: Path, ocr: str = "auto", dpi: int = 200, engine: Any = None) -> list[Page]:
    """Every page of a PDF. `ocr`: "auto" reads a page by OCR only when it has no text layer,
    "always" reads every page by OCR, "never" keeps the text layer (a page without one is empty)."""
    return list(iter_pdf_pages(path, ocr, dpi, engine))


def iter_pdf_pages(path: Path, ocr: str = "auto", dpi: int = 200, engine: Any = None) -> Iterator[Page]:
    """A PDF's pages one at a time, as `pdf_pages` reads them: a step that looks at one page at a
    time holds one page's words, not the document's."""
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        for i, pg in enumerate(pdf.pages):
            words: list[Word] = []
            if ocr != "always":
                words = group_lines(pg.extract_words(extra_attrs=["size"]))
            # a page's parsed characters, released once its words are taken: pdfplumber keeps
            # every page it has read until the file closes (seen 2026-11-05: 15.8 GB for a
            # made-up 750-page return)
            pg.close()
            if words or ocr == "never":
                yield Page(i, float(pg.width), float(pg.height), words, "text layer")
                continue
            yield Page(i, float(pg.width), float(pg.height), _ocr_pdf_page(path, i, dpi, engine), "OCR")


def _ocr_pdf_page(path: Path, index: int, dpi: int, engine: Any) -> list[Word]:
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise OcrUnavailable(f"page render unavailable: {exc}") from exc
    with pdfium.PdfDocument(str(path)) as doc:
        page = doc[index]
        w_pt, h_pt = page.get_size()
        image = page.render(scale=dpi / 72).to_pil()
        page.close()
    return ocr_image(image, w_pt, h_pt, engine)


def image_pages(path: Path, engine: Any = None) -> list[Page]:
    """An image file, one page per frame, read by OCR. Its size in points assumes the DPI the
    file records (else 200), so a scan's geometry comes out at the scale a PDF page would."""
    from PIL import Image, ImageSequence
    pages: list[Page] = []
    with Image.open(path) as img:
        dpi = img.info.get("dpi", (200, 200))[0] or 200
        for i, frame in enumerate(ImageSequence.Iterator(img)):
            frame = frame.convert("RGB")
            w_pt, h_pt = frame.width * 72 / dpi, frame.height * 72 / dpi
            pages.append(Page(i, w_pt, h_pt, ocr_image(frame, w_pt, h_pt, engine), "OCR"))
    return pages


def iter_pages(path: Path, ocr: str = "auto", dpi: int = 200, engine: Any = None) -> Iterator[Page]:
    """`read_pages`, one page at a time."""
    if path.suffix.lower() in IMAGE_SUFFIXES:
        yield from image_pages(path, engine)
    else:
        yield from iter_pdf_pages(path, ocr, dpi, engine)


def page_count(path: Path) -> int:
    """How many pages `read_pages` gives, without reading them."""
    if path.suffix.lower() in IMAGE_SUFFIXES:
        from PIL import Image
        with Image.open(path) as img:
            return getattr(img, "n_frames", 1)
    import pymupdf
    with pymupdf.open(path) as doc:
        return doc.page_count


def read_pages(path: Path, ocr: str = "auto", dpi: int = 200, engine: Any = None) -> list[Page]:
    if path.suffix.lower() in IMAGE_SUFFIXES:
        return image_pages(path, engine)
    return pdf_pages(path, ocr, dpi, engine)
