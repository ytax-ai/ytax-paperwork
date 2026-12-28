# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Locate sensitive fields in display order, with page-relative rectangles for review."""
from __future__ import annotations

import hashlib
import io
import json
import re
import statistics
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
from PIL import Image

from . import library, redact
from .layout import GUTTER, Segment, _lines, _segments
from .suggest import _ADDRESS, _birth_parts, _sentence_caption, _table_heading, _whose, page_suggestions, variants
from .words import IMAGE_SUFFIXES, Page, Word, group_lines, ocr_image

Box = tuple[float, float, float, float]

# Match from the beginning of a field, after its printed box number or owner.
_OWNER = (r"(?:your|taxpayer|spouse|dependent|employee|recipient|account holder|beneficiary|borrower|"
          r"student|participant|shareholder|partner|payer|employer|preparer|lender)(?:['’]s)?")
_FIELD_PREFIX = re.compile(r"^(?:(?:box\s+)?(?:\(\d{1,2}\)|\d{1,2}[a-z]?|[a-z](?:/[a-z])?)\.?\s+)?"
                           rf"(?:(?P<owner>{_OWNER}(?:\s*/\s*{_OWNER})?)\s+)?", re.I)
_FIELDS = {
    "IP PIN": r"identity protection (?:personal identification number|pin)(?:\s*\(ip pin\))?|\bip[\s-]*pin\b",
    "Routing number": r"(?:bank\s+|aba\s+)?routing(?:\s+transit)?\s+(?:number|no\.?)|\baba number\b",
    "Tax ID": r"(?:social security|soc\.?\s+sec\.?|identification|claim)\s+(?:number\b|no\b\.?|#)"
              r"(?:\s*\((?:ssn|tin|ein|itin)\))?|\b(?:ssn|tin|ein|itin)\b",
    "Account number": r"(?:bank\s+)?(?:account|acct\.?)\s*(?:number\b|no\.?(?!\w)|#)",
    "Date of birth": r"date of birth|birth ?date|\bdob\b",
    "Name": r"name of (?:the )?(?:taxpayer|spouse|dependent|employee|recipient|account holder|payer|employer)\b|"
            r"(?:(?:first|last|middle|full|legal)\s+)?name\b(?!\s+of\b)(?:\s+and\s+(?:middle\s+)?initial\b)?",
    "Address": r"(?:(?:home|street|mailing)\s+)?address\b|city,?\s+(?:or\s+)?town\b|zip code\b",
    "Email": r"e-?mail(?:\s+address)?\b",
    "Telephone": r"(?:daytime\s+)?(?:telephone|phone)(?:\s+(?:number|no\.?))?\b",
    "Control number": r"control\s+(?:number|no\.?)\b",
}
_CAPTION = re.compile("|".join(f"(?P<f{i}>{p})" for i, p in enumerate(_FIELDS.values())), re.I)
_FIELD_NAMES = tuple(_FIELDS)
_PIN_LABEL = re.compile(r"\b(?:identity protection (?:personal identification number|pin)|ip[\s-]*pin)\b", re.I)
_COLON = re.compile(r"^\s*[:#.\-–]\s*")
_NAME_ADDRESS = re.compile(r"^\s*,?\s*(?:street\s+)?address\b", re.I)
_DEPENDENTS = re.compile(r"^dependents\b", re.I)
_DEPENDENT_NAME = re.compile(r"^(?:(?:\(\d+\)|\d+\.?)\s+)?(?:first|last) name\b", re.I)
_OWNER_ID = re.compile(r"(?:id|identification)\b(?:\s+(?:number\b|no\b\.?|#))?"
                       r"(?:\s*\((?:ssn|tin|ein|itin)\))?(?=\s*(?:$|[:#.]|\d))", re.I)
_STUDENT_ID = re.compile(r"student(?:['’]s)?\s+(?:id|identification)\b", re.I)
_PAID_BY_NAME = re.compile(r"paid by\s*\(\s*name\b", re.I)
_BORN = re.compile(r"\bborn\s*:?\s+(?:on\s+)?", re.I)
_BIRTH_INTRO = re.compile(r"^(?:\([^()]+\)\s*:?\s*|born\s*:?\s+(?:on\s+)?)", re.I)
_MONTHS = ("January", "February", "March", "April", "May", "June",
           "July", "August", "September", "October", "November", "December")
_MONTH_NUMBER = {m[:3].lower(): i for i, m in enumerate(_MONTHS, 1)}
_MONTH = "|".join(m if len(m) == 3 else rf"{m[:3]}(?:{m[3:]}|\.)?" for m in _MONTHS)
_NAMED_BIRTH = re.compile(rf"(?P<month>{_MONTH})\s+(?P<day>\d{{1,2}}),?\s+(?P<year>\d{{4}})", re.I)
_BIRTH_VALUE = re.compile(
    rf"(?<!\w)(?:\d{{4}}-\d{{2}}-\d{{2}}|{_NAMED_BIRTH.pattern}|"
    r"\d{1,2}\s*[/.\- ]\s*\d{1,2}\s*[/.\- ]\s*(?:\d{4}|\d{2})|\d{8})(?!\w)",
    re.I,
)
_NAME_BIRTH_HEADINGS = re.compile(rf"^name\s+{_FIELDS['Date of birth']}$", re.I)
_INSTRUCTIONS = re.compile(r"^(?:\s*\([^)]*\))+\s*$")
_PO_BOX = re.compile(r"^p\.?\s*o\.?\s+box\b", re.I)
_STREET_LIKE = re.compile(r"^\d+[a-z]?\s+[^\d\W]", re.I)
_CITY = re.compile(r"^(?=.*[^\W\d_])[\w ,./\u2019'()-]+\s+[A-Z]{2}\s+\d{5}(?:-\d{4})?$")
_UNIT = re.compile(r"^(?:apt|suite|unit|floor)\b[ .]+\S+", re.I)
_HEADING = re.compile(r"\b(?:summary|worksheet|instructions|statement|schedule|section|reconciliation)\b", re.I)
_ORDINARY_NUMBER = re.compile(r"\b(?:invoice|reference|transaction|amount|balance|subtotal|tax year)\b", re.I)
_CLAIM_NUMBER = r"\d{3}-\d{2}-\d{4}[A-Z](?:\d)?"
_TAX_ID = re.compile(r"(?:\d{3}[- ]\d{2}[- ]\d{4}|\d{2}[- ]\d{7}|\d(?:[\s-]*\d){8}|"
                     rf"[xX*]{{3}}[- ]?[xX*]{{2}}[- ]?\d{{4}}|{_CLAIM_NUMBER})$", re.I)
_ACCOUNT = re.compile(r"[a-z\d*x]+(?:[ -][a-z\d*x]+)*$", re.I)
_PHONE = re.compile(r"(?:\+?1[-. ]?)?(?:\(\d{3}\)\s*|\d{3}[-. ]?)\d{3}[-. ]?\d{4}(?:\s*(?:x|ext\.?)\s*\d+)?$", re.I)
_EMAIL = re.compile(next(p["regex"] for p in library.PATTERNS if p["id"] == "email"))
_ID_SHAPES = [re.compile(p["regex"]) for p in library.FIND_SHAPES if p["id"] in {"ssn", "ssn-masked", "ein"}]
_ID_SHAPES.append(re.compile(rf"(?<![\w-]){_CLAIM_NUMBER}(?!\w)", re.I))
_PERSON_ROLE = (r"your|taxpayer|spouse|dependent|employee|recipient|borrower|beneficiary|student|"
                r"payee|claimant|participant|account holder|parent|child|shareholder|partner|preparer")
_PERSON_NAME_CAPTION = re.compile(
    rf"(?:(?:{_OWNER}\s*/\s*)?(?:{_PERSON_ROLE})(?:['’]s)?\s+"
    rf"(?:(?:first|middle|last|full|legal)\s+)*name\b(?!\s+of\b)|name of (?:the )?(?:{_PERSON_ROLE})\b)", re.I,
)
_NAME_PART = re.compile(r"(?:first|middle|last) name\b", re.I)
_PROVIDER_NAME_CAPTION = re.compile(r"^provider\s*\(\s*name\b", re.I)
_NAME_TITLE = re.compile(r"^(?:mr|mrs|ms|miss|dr)\.?\s+", re.I)
_DASH_TRANSLATION = str.maketrans("‐‑‒–—−", "------")


@dataclass(frozen=True)
class Finding:
    page: int                     # zero-based, as with words.Page
    kind: str
    label: str
    boxes: tuple[Box, ...]         # relative to the visible page, in its displayed orientation
    value: str = ""
    review: bool = False
    reason: str = ""

    def record(self, name: str, digest: str) -> dict:
        data = asdict(self)
        # Keep the caption type and geometry stable even when OCR returns the same string twice.
        identity = json.dumps([name, digest, self.page, self.kind, self.label, self.boxes, self.reason])
        return {**data, "id": hashlib.sha256(identity.encode()).hexdigest(), "file": name,
                "group_value": self.value.casefold().translate(_DASH_TRANSLATION)}


def box_of(word: Word) -> Box:
    return word.ink or (word.x0, word.top, word.x1, word.bottom)


def relative(box, width: float, height: float) -> Box:
    x0, y0, x1, y1 = box
    return tuple(round(max(0.0, min(1.0, float(v))), 7)
                 for v in (x0 / width, y0 / height, x1 / width, y1 / height))


def _bounds(words: list[Word], width: float, height: float) -> Box:
    ink = [box_of(w) for w in words]
    pad = max(b[3] - b[1] for b in ink) * 0.12 if any(w.ink for w in words) else 0
    return relative((min(b[0] for b in ink) - pad, min(b[1] for b in ink) - pad,
                     max(b[2] for b in ink) + pad, max(b[3] for b in ink) + pad), width, height)


def _span(seg: Segment, start: int, end: int) -> list[Word]:
    words, offset = [], 0
    for word in seg.words:
        stop = offset + len(word.text)
        if offset < end and stop > start:
            words.append(word)
        offset = stop + 1
    return words


def _label(text: str):
    # Try from the start first so a short caption such as "a Name" can also be a real name field.
    prefix = _FIELD_PREFIX.match(text)
    owner = prefix.group("owner")
    if owner and not _STUDENT_ID.match(text, prefix.start("owner")):
        if identity := _OWNER_ID.match(text, prefix.end()):
            return "Tax ID", identity.end()
    if payer := _PAID_BY_NAME.match(text):
        return "Name", payer.end()
    match = _CAPTION.match(text, prefix.end()) or _CAPTION.match(text)
    if match and not _sentence_caption(text[:match.end()]):
        return _FIELD_NAMES[int(match.lastgroup[1:])], match.end()
    if pin := _PIN_LABEL.search(text):
        return "IP PIN", pin.end()
    return None


def _valid_birth_date(value: str) -> bool:
    if _birth_parts(value):
        return True
    named = _NAMED_BIRTH.fullmatch(value)
    if not named and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        if named:
            date(int(named["year"]), _MONTH_NUMBER[named["month"][:3].lower()], int(named["day"]))
        else:
            date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _valid(text: str, kind: str) -> tuple[bool, bool]:
    """Return whether this resembles the field and whether its format merits a recommendation."""
    value = text.strip().translate(_DASH_TRANSLATION)
    digits = re.sub(r"\D", "", value)
    if kind == "Tax ID":
        fits = _TAX_ID.fullmatch(value) is not None
        return fits, fits
    if kind == "IP PIN":
        fits = re.fullmatch(r"\d(?:[\s-]*\d){5}", value) is not None
        return fits, fits
    if kind == "Routing number":
        fits = re.fullmatch(r"\d(?:[\s-]*\d){8}", value) is not None
        valid = fits and any(ch != "0" for ch in digits) and sum(
            int(ch) * (3, 7, 1)[i % 3] for i, ch in enumerate(digits)
        ) % 10 == 0
        return fits, valid
    if kind in {"Account number", "Control number"}:
        valid = (_ACCOUNT.fullmatch(value) is not None and 1 <= len(digits) <= 34
                 and len(value.split()) <= 4
                 and all(any(c.isdigit() for c in part) or set(part.lower()) <= {"x", "*"}
                         for part in value.replace("-", " ").split()))
        return valid, valid
    if kind == "Date of birth":
        valid = _valid_birth_date(value)
        return valid, valid
    if kind == "Email":
        valid = _EMAIL.fullmatch(value) is not None
        return valid, valid
    if kind == "Telephone":
        valid = _PHONE.fullmatch(value) is not None
        return valid, valid
    if kind == "Address":
        validated = bool(_ADDRESS.match(value) or _PO_BOX.match(value) or _CITY.match(value) or _UNIT.match(value))
        return validated or bool(_STREET_LIKE.match(value) and not _table_heading(value)), validated
    parts = value.split()
    if "@" in value or re.search(r"\bwww\b|\.com\b", value, re.I):
        return False, False
    valid = (1 <= len(parts) <= 7 and not (_table_heading(value) or _HEADING.search(value))
             and all(any(ch.isalpha() for ch in part)
                     and all(ch.isalpha() or ch in "'’-,.‐‑" for ch in part) for part in parts))
    return valid, valid


def _nearby(segs: list[Segment], cap: Segment, line_h: float) -> tuple[list[Segment], list[Segment]]:
    def lane(s):
        return cap.x0 - GUTTER <= s.x0 < min(cap.x1 + GUTTER, cap.reach)
    right = [s for s in segs if s.line == cap.line and 0 < s.x0 - cap.x1 <= 9 * GUTTER]
    below = [s for s in segs if cap.line < s.line and s.top - cap.bottom <= 3.5 * line_h and lane(s)]
    return sorted(right, key=lambda s: s.x0)[:1], sorted(below, key=lambda s: (s.line, s.x0))


def _candidate(seg: Segment, kind: str, segs: list[Segment], line_h: float) -> tuple[str, list[Word]]:
    """Join small numeric boxes for a field that expects a fixed-width value."""
    if (kind not in {"Tax ID", "IP PIN", "Routing number", "Date of birth"}
            or not re.fullmatch(r"\d{1,4}", seg.text)):
        return seg.text, seg.words
    run, end = [seg], seg.x1
    for s in sorted((s for s in segs if s.line == seg.line and s.x0 >= seg.x1), key=lambda s: s.x0):
        if s.x0 - end > 2.2 * line_h or not re.fullmatch(r"\d{1,4}", s.text):
            break
        run.append(s)
        end = s.x1
    return " ".join(s.text for s in run), [word for s in run for word in s.words]


def _company(label: str) -> bool:
    return _whose(label) == "the payer's" or bool(
        re.search(r"\blender\b", label, re.I) and not re.search(r"\bborrower\b", label, re.I))


def _fields(segs, page: int, width: float, height: float, line_h: float) -> list[Finding]:
    found, table_headings = _birth_table(segs, page, width, height, line_h)
    dependents = [s.line for s in segs if _DEPENDENTS.match(s.text)]
    for cap in segs:
        matched = _label(cap.text)
        if matched is None or id(cap) in table_headings:
            continue
        kind, end = matched
        label = cap.text[:end]
        company = _company(label)
        right, below = _nearby(segs, cap, line_h)
        if kind == "Name" and _DEPENDENT_NAME.match(cap.text) and any(0 <= cap.line - row <= 12 for row in dependents):
            cells = [s for s in segs if s.line == cap.line and s.x0 > cap.x1]
            names = [s for s in cells if _label(s.text) is None and _valid(s.text, "Name")[0]]
            if names:
                found.extend(Finding(page, kind, label, (_bounds(s.words, width, height),), s.text,
                                     review=any(w.ink for w in s.words)) for s in names)
                continue
        rest = cap.text[end:]
        combined_address = kind == "Name" and bool(_NAME_ADDRESS.match(rest))
        # Compound name/address captions introduce a line for each value. Other fields have one.
        remainder = _COLON.sub("", rest).strip()
        choices = []
        if remainder and not (combined_address or _INSTRUCTIONS.fullmatch(remainder) or _label(remainder)):
            words = _span(cap, cap.text.find(remainder, end), len(cap.text))
            choices.append(_birth_candidate(remainder, words) if kind == "Date of birth" else (remainder, words))
        # An inline name value occupies the field even when its format is invalid.
        if not choices or (kind != "Name" and not _valid(choices[0][0], kind)[0]):
            near_below = below[:1] if below and below[0].top - cap.bottom <= 1.65 * line_h else []
            for other in right + near_below:
                if _label(other.text) is None:
                    value, words = _candidate(other, kind, segs, line_h)
                    choices.append(_birth_candidate(value, words) if kind == "Date of birth" else (value, words))
            if kind == "Date of birth" and not any(_valid(value, kind)[0] for value, _ in choices):
                above = [s for s in segs if s.line == cap.line - 1 and cap.top - s.bottom <= line_h
                         and cap.x0 - GUTTER <= s.x0 <= cap.x1]
                if above:
                    value, words = _candidate(min(above, key=lambda s: s.x0), kind, segs, line_h)
                    choices.append(_birth_candidate(value, words))
        zip_field = kind == "Address" and re.search(r"\bzip code\b", label, re.I)
        if zip_field:
            eligible = [(v, w, True) for v, w in choices if w and re.fullmatch(r"\d{5}(?:-\d{4})?", v)]
        else:
            eligible = [(v, w, _valid(v, kind)[1]) for v, w in choices if w and _valid(v, kind)[0]]
        if not eligible:
            important = kind in {"IP PIN", "Routing number", "Tax ID", "Date of birth"}
            important |= kind == "Account number" and bool(choices)
            if not company and (important or kind == "Name" and not choices and label.casefold().strip() != "name"):
                found.append(Finding(page, kind, label, (), review=True, reason="Field value could not be located"))
            continue
        ambiguous = len(eligible) > 1
        for value, words, confident in eligible:
            if company and kind in {"Name", "Address", "Telephone", "Email", "Control number"}:
                continue
            from_image = any(w.ink is not None for w in words)
            reason = ("More than one nearby value" if ambiguous else "Payer or employer field" if company
                      else "Check the value's format" if not confident else "Check this control number"
                      if kind == "Control number" else "Read by OCR. Check the marked area." if from_image else "")
            found.append(Finding(page, kind, label, (_bounds(words, width, height),), value,
                                 bool(reason), reason))
        if not company and not ambiguous and not zip_field and (combined_address or kind == "Address"):
            # Continue only through address-shaped street, unit and city/ZIP lines.
            words = eligible[0][1]
            following = False
            for item in below:
                if item.words == words:
                    following = True
                    continue
                if not following:
                    continue
                if _label(item.text) or not _valid(item.text, "Address")[1]:
                    break
                from_image = any(w.ink is not None for w in item.words)
                found.append(Finding(page, "Address", label, (_bounds(item.words, width, height),), item.text,
                                     from_image, "Read by OCR. Check the marked area." if from_image else ""))
    return found


def _overlaps(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]

def _postal_blocks(segs, page: int, width: float, height: float, line_h: float, known: list[Box]) -> list[Finding]:
    """Street and locality together can identify an address even when a letter lacks a caption."""
    found = []
    for street in segs:
        if not (_ADDRESS.match(street.text) or _PO_BOX.match(street.text)) or _table_heading(street.text):
            continue
        before = next((s for s in reversed(segs) if s.line < street.line and abs(s.x0 - street.x0) <= GUTTER
                       and street.top - s.bottom <= 3 * line_h and _label(s.text)), None)
        if before and _company(before.text):
            continue
        if any(_overlaps(_bounds(street.words, width, height), box) for box in known):
            continue
        following = next((s for s in segs if s.line == street.line + 1 and abs(s.x0 - street.x0) <= GUTTER
                          and s.top - street.bottom <= 1.65 * line_h and _CITY.match(s.text)), None)
        if not following and not re.search(r"\b[A-Z]{2}\s+\d{5}(?:-\d{4})?$", street.text):
            continue
        for item in ([street, following] if following else [street]):
            box = _bounds(item.words, width, height)
            if not any(_overlaps(box, prior) for prior in known):
                found.append(Finding(page, "Address", "Postal address block", (box,), item.text,
                                     True, "Check this address"))
                known.append(box)
        name = next((s for s in segs if s.line == street.line - 1 and abs(s.x0 - street.x0) <= GUTTER
                     and street.top - s.bottom <= 1.65 * line_h and _label(s.text) is None
                     and 2 <= len(s.words) <= 5 and _valid(s.text, "Name")[0]), None)
        if name:
            box = _bounds(name.words, width, height)
            if not any(_overlaps(box, prior) for prior in known):
                found.append(Finding(page, "Name", "Postal address block", (box,), name.text,
                                     True, "Check the addressee"))
                known.append(box)
    return found


def _birth_candidate(value: str, words: list[Word]) -> tuple[str, list[Word]]:
    """Trim any trailing text from a date at the start of a field value."""
    intro = _BIRTH_INTRO.match(value)
    match = _BIRTH_VALUE.match(value.translate(_DASH_TRANSLATION), intro.end() if intro else 0)
    if not match:
        return value, words
    return value[match.start():match.end()], _span(Segment(words, 0), *match.span())


def _birth_findings(seg: Segment, match: re.Match, name: str, page: int, width: float, height: float,
                    label: str) -> list[Finding]:
    fields = [("Date of birth", seg.text[match.start():match.end()], _span(seg, *match.span()))]
    if name and _valid(name, "Name")[0]:
        fields.append(("Name", name, _span(seg, 0, len(name))))
    found = []
    for kind, value, words in fields:
        ocr = any(w.ink is not None for w in words)
        found.append(Finding(page, kind, label, (_bounds(words, width, height),), value,
                             ocr, "Read by OCR. Check the marked area." if ocr else ""))
    return found


def _birth_table(segs: list[Segment], page: int, width: float, height: float, line_h: float
                 ) -> tuple[list[Finding], set[int]]:
    """Read rows under paired Name and Date of birth column headings."""
    rows = {}
    for seg in segs:
        rows.setdefault(seg.line, []).append(seg)
    found, headings = [], set()
    birth_heading = _FIELDS["Date of birth"]
    for i, row in rows.items():
        for col, head in enumerate(row):
            paired = _NAME_BIRTH_HEADINGS.fullmatch(head.text)
            adjacent = not paired and head.text.casefold() == "name" and col + 1 < len(row) and re.fullmatch(
                birth_heading, row[col + 1].text, re.I)
            if not (paired or adjacent):
                continue
            date_head = row[col + 1] if adjacent else head
            right = date_head.reach
            bottom = max(head.bottom, date_head.bottom)
            table = []
            for j in range(i + 1, len(rows)):
                cells = [cell for cell in rows[j] if head.x0 - GUTTER <= cell.x0 < right]
                if not cells or cells[0].top - bottom > 2 * line_h:
                    break
                cell_words = [word for cell in cells for word in cell.words if word.x0 < right]
                value = Segment(cell_words, j)
                match = _BIRTH_VALUE.search(value.text.translate(_DASH_TRANSLATION))
                if not match or not _valid_birth_date(match.group()):
                    break
                name = value.text[:match.start()].strip()
                if not name or not _valid(name, "Name")[0]:
                    break
                if adjacent and _span(value, *match.span())[0].x0 < date_head.x0 - GUTTER:
                    break
                table.extend(_birth_findings(value, match, name, page, width, height, "Name and date of birth"))
                bottom = max(cell.bottom for cell in cells)
            if table:
                found.extend(table)
                headings.update((id(head), id(date_head)))
    return found, headings


def _name_and_birth_date(seg: Segment, page: int, width: float, height: float) -> list[Finding]:
    born = _BORN.search(seg.text)
    if not born:
        return []
    match = _BIRTH_VALUE.match(seg.text.translate(_DASH_TRANSLATION), born.end())
    if not match or not _valid_birth_date(match.group()):
        return []
    before = seg.text[:born.start()].rstrip()
    name = before.rstrip(",(").rstrip() if before.endswith((",", "(")) else ""
    return _birth_findings(seg, match, name, page, width, height, "Born")


def locate(words: list[Word], page: int, width: float, height: float) -> list[Finding]:
    """Typed caption/value pairs, plus a review fallback for strong standalone ID shapes."""
    if not words:
        return []
    segs = [seg for i, line in enumerate(_lines(words)) for seg in _segments(line, i, width)]
    line_h = statistics.median(w.bottom - w.top for w in words) or 8
    found = _fields(segs, page, width, height, line_h)
    known = [box for item in found for box in item.boxes]
    for seg in segs:
        for item in _name_and_birth_date(seg, page, width, height):
            if item.boxes[0] not in known:
                found.append(item)
                known.extend(item.boxes)
    found.extend(_postal_blocks(segs, page, width, height, line_h, known))
    for seg in segs:
        text = seg.text.translate(_DASH_TRANSLATION)
        for pattern in _ID_SHAPES:
            for match in pattern.finditer(text):
                box = _bounds(_span(seg, *match.span()), width, height)
                if not any(_overlaps(box, previous) for previous in known):
                    found.append(Finding(page, "Tax ID", "Number format", (box,), match.group(), True,
                                         "Possible tax ID without a matching field label"))
                    known.append(box)
    return sorted(found, key=lambda item: (not item.review, item.boxes[0][1:2] if item.boxes else ()))


def _ocr_region(page, rect) -> list[Word]:
    pix = page.get_pixmap(clip=rect, dpi=200, alpha=False)
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    words = ocr_image(image, rect.width, rect.height)
    moved = []
    for word in words:
        x0, y0, x1, y1 = box_of(word)
        box = (x0 + rect.x0, y0 + rect.y0, x1 + rect.x0, y1 + rect.y0)
        moved.append(Word(word.x0 + rect.x0, word.top + rect.y0, word.x1 + rect.x0, word.bottom + rect.y0,
                          word.text, word.size, word.line_no, box, word.piece))
    return moved


def _group(words: list[Word]) -> list[Word]:
    if not words:
        return []
    # A diagonal stamp can have a very tall box that overlaps several printed rows.
    # Read such boxes separately so they cannot join unrelated caption and value lines.
    line_height = statistics.median(w.bottom - w.top for w in words)
    normal, tall = [], []
    for word in words:
        row = dict(x0=word.x0, top=word.top, x1=word.x1, bottom=word.bottom,
                   text=word.text, size=word.size, ink=word.ink, piece=word.piece)
        if word.bottom - word.top > 3 * line_height:
            tall.append(row)
        else:
            normal.append(row)
    grouped = group_lines(normal, ocr=True)
    next_line = grouped[-1].line_no + 1 if grouped else 0
    return grouped + [replace(w, line_no=w.line_no + next_line) for w in group_lines(tall, ocr=True)]


def terms_for(findings: list[Finding]) -> dict[str, str]:
    terms = {}
    for item in findings:
        if (len(item.value.split()) < 2 or item.label in {
                "Number format", "Repeated value", "Other detection rules", "Your string", "Your pattern",
            } or _company(item.label)):
            continue
        if item.kind in {"Address", "Control number", "Date of birth"} and len(item.value) < 6:
            continue
        values = [item.value]
        if item.kind == "Name":
            values.extend(variants(item.value, "name or address"))
        for value in values:
            if len(value.split()) > 1:
                terms[value.casefold().translate(_DASH_TRANSLATION)] = item.kind
    return terms


def _personal_name_field(caption: str, value: str) -> bool:
    """Trust the field's role or structure. Name-like spelling alone is too broad."""
    prefix = _FIELD_PREFIX.match(caption)
    start = prefix.start("owner") if prefix.group("owner") else prefix.end()
    name_part = _NAME_PART.match(caption, prefix.end())
    if value and (not _valid(value, "Name")[0] or (len(value.split()) == 1 and not name_part)):
        return False
    return bool(
        name_part or _PERSON_NAME_CAPTION.match(caption, start) or _PAID_BY_NAME.match(caption)
        or caption in {"Born", "Name and date of birth"}
        or (_PROVIDER_NAME_CAPTION.match(caption) and _NAME_TITLE.match(value))
    )


def _legacy_terms(page: Page, labels: list[dict] | None = None) -> dict[str, str]:
    kinds = {"ID number": "Tax ID", "account number": "Account number", "date of birth": "Date of birth",
             "telephone": "Telephone", "e-mail": "Email"}
    terms = {}
    selected = {lab["id"] for lab in labels or ()}
    for item in page_suggestions(page, labels):
        if _company(item.caption) or item.whose == "the payer's" or _STUDENT_ID.search(item.caption):
            continue
        if item.rule.startswith("pattern:") and (labels is not None or item.kind != "ID number"):
            continue
        kind = kinds.get(item.kind)
        if not kind:
            kind = "Address" if _valid(item.value, "Address")[1] else "Name"
        if kind == "Name":
            if item.rule.startswith("label:own:"):
                kind = "Label"
            elif not _personal_name_field(item.caption, item.value):
                continue
        if labels is not None and not item.rule.startswith("label:own:"):
            label_kind = _LABEL_KIND.get(kind)
            if label_kind and label_kind not in selected:
                continue
        if kind == "Label":
            terms[item.value.casefold().translate(_DASH_TRANSLATION)] = kind
            continue
        if not _valid(item.value, kind)[0]:
            if kind != "Tax ID" or item.rule != "label:id-number" or not _valid(item.value, "Control number")[0]:
                continue
        terms[item.value.casefold().translate(_DASH_TRANSLATION)] = kind
    return terms


def repeats(findings: list[Finding], pages: list[Page], terms: dict[str, str], *, legacy: bool = False) -> list[Finding]:
    """Locate additional matches without applying a rule to the whole document."""
    if not terms:
        return []
    alternatives = "|".join(re.escape(value) for value in sorted(terms, key=len, reverse=True))
    matcher = re.compile(r"(?<![\w@])(?:" + alternatives + r")(?![\w@])", re.I)
    used = {}
    for item in findings:
        used.setdefault(item.page, []).extend(item.boxes)
    repeats = []
    for page in pages:
        known = used.setdefault(page.index, [])
        for i, line in enumerate(_lines(page.words)):
            for seg in _segments(line, i, page.width):
                text = seg.text.translate(_DASH_TRANSLATION)
                for match in matcher.finditer(text):
                    kind = terms.get(match.group().casefold())
                    if kind not in {"Name", "Address", "Email", "Telephone"} and _ORDINARY_NUMBER.search(text):
                        continue
                    box = _bounds(_span(seg, *match.span()), page.width, page.height)
                    if not any(_overlaps(box, previous) for previous in known):
                        if kind:
                            label = "Other detection rules" if legacy else "Repeated value"
                            reason = "Check this additional match" if legacy else "Check this separate occurrence"
                            repeats.append(Finding(page.index, kind, label, (box,), match.group(), True, reason))
                            known.append(box)
    return repeats


def _pdf_words(page, include_ocr: bool, always_ocr: bool) -> tuple[list[Word], list[Box]]:
    words = []
    for word in page.get_text("words"):
        rect = (pymupdf.Rect(word[:4]) * page.rotation_matrix) & page.rect
        if not rect.is_empty:
            words.append(Word(*rect, word[4], rect.height, 0))
    if not include_ocr:
        return _group(words), []
    image_regions = [pymupdf.Rect(info["bbox"]) * page.rotation_matrix & page.rect
                     for info in page.get_image_info()]
    image_regions = [rect for rect in image_regions if rect.width >= 18 and rect.height >= 10]
    regions = [page.rect] if always_ocr or not words else list(dict.fromkeys(tuple(b) for b in image_regions))
    unreadable, from_images = [], []
    for region in regions:
        rect = pymupdf.Rect(region)
        try:
            read = _ocr_region(page, rect)
        except (RuntimeError, redact.ReviewRequired):
            read = []
        if not read:
            unreadable.append(relative(rect, page.rect.width, page.rect.height))
        for word in read:
            # A selectable word may also be rendered over a scan. Use the text box when it
            # identifies the same word; keep OCR-only words for the surrounding fields.
            if not any(w.text.casefold() == word.text.casefold() and _overlaps(box_of(w), box_of(word))
                       for w in words + from_images):
                from_images.append(word)
    return _group(words + from_images), unreadable


@contextmanager
def document(path: Path):
    """Open the visible form appearance used by both detection and the writing pass."""
    pymupdf.TOOLS.set_small_glyph_heights(True)
    with TemporaryDirectory(prefix="ytax-paperwork-review-") as tmp:
        flat = Path(tmp) / "form.pdf"
        if redact.is_form(path):
            redact.flatten(path, flat)
            path = flat
        with pymupdf.open(path) as doc:
            redact.preflight(doc, allow_scan=True)
            yield doc


def read_document(path: Path, on_page=None, *, include_ocr: bool = True, always_ocr: bool = False):
    """Read PDF text plus image regions, or every frame of an image, using display coordinates."""
    findings = []
    pages = []
    if path.suffix.lower() in IMAGE_SUFFIXES:
        with Image.open(path) as frames:
            dpi = frames.info.get("dpi", (200, 200))[0] or 200
            for i in range(frames.n_frames):
                if on_page:
                    on_page(i, frames.n_frames)
                frames.seek(i)
                width, height = frames.width * 72 / dpi, frames.height * 72 / dpi
                try:
                    words = ocr_image(frames, width, height) if include_ocr else []
                except RuntimeError:
                    words = []
                words = _group(words)
                pages.append(Page(i, width, height, words, "OCR"))
                findings += locate(words, i, width, height) if words else [
                    Finding(i, "Unreadable image", "", ((0, 0, 1, 1),), review=True,
                            reason="OCR found no readable text")]
        return findings, pages
    with document(path) as doc:
        for page in doc:
            if on_page:
                on_page(page.number, len(doc))
            words, unreadable = _pdf_words(page, include_ocr, always_ocr)
            pages.append(Page(page.number, page.rect.width, page.rect.height, words, "text layer"))
            findings += locate(words, page.number, page.rect.width, page.rect.height)
            findings.extend(Finding(page.number, "Unreadable image", "", (box,), review=True,
                                    reason="OCR found no readable text") for box in unreadable)
    return findings, pages


def scan(path: Path, on_page=None, *, include_ocr: bool = True, always_ocr: bool = False,
         rules: redact.Rules | None = None) -> list[Finding]:
    found, pages = read_document(path, on_page, include_ocr=include_ocr, always_ocr=always_ocr)
    found = complete(found, pages, rules=rules)
    if rules is None:
        return found
    terms = {value: kind for value, kind in terms_for(found).items() if not rules.kept(value)}
    return found + repeats(found, pages, terms)


_LABEL_KIND = {
    "Name": "name", "Address": "address", "Account number": "account", "Control number": "control",
    "Telephone": "telephone", "Email": "email", "Date of birth": "birth-date",
}
_PATTERN_KIND = {
    "ssn": "Tax ID", "ssn-masked": "Tax ID", "ein": "Tax ID", "nine-digits": "Tax ID",
    "telephone": "Telephone", "email": "Email", "masked-account": "Account number",
}


def _selected_label(item: Finding, labels: list[dict]) -> bool:
    if item.label == "Number format" or not item.label:
        return False
    if item.kind == "Name" and not _personal_name_field(item.label, item.value):
        # An expressly configured custom caption is still an instruction to find its value.
        return any(lab["id"].startswith("own:") and lab["compiled"].search(item.label) for lab in labels)
    actual = _LABEL_KIND.get(item.kind)
    if item.kind == "Tax ID":
        actual = ("ssn" if re.search(r"social security|soc\.?\s+sec|\bssn\b", item.label, re.I)
                  else "id-number")
    return any(lab["id"] == actual or (lab["id"].startswith("own:") and lab["compiled"].search(item.label))
               for lab in labels)


def _own_variants(value: str) -> list[str]:
    if _valid_birth_date(value):
        return variants(value, "date of birth")
    if _valid(value, "Tax ID")[0]:
        return variants(value, "ID number")
    if _valid(value, "Address")[1] or (len(value.split()) > 1 and _valid(value, "Name")[0]):
        return variants(value, "name or address")
    return []


def _rule_matches(pages: list[Page], rules: redact.Rules) -> list[Finding]:
    searches = []
    for value in dict.fromkeys(v for term in rules.literals for v in [term, *_own_variants(term)]):
        phrase = r"\s+".join(re.escape(word) for word in value.translate(_DASH_TRANSLATION).split())
        if phrase:
            searches.append((re.compile(r"(?<![\w@])" + phrase + r"(?![\w@])", re.I), "String", "Your string"))
    named = {p["regex"]: _PATTERN_KIND[p["id"]] for p in library.PATTERNS}
    searches.extend((p, named.get(p.pattern, "Pattern"), "Your pattern") for p in rules.patterns)
    if not searches:
        return []
    found = {}
    for page in pages:
        for i, line in enumerate(_lines(page.words)):
            for seg in _segments(line, i, page.width):
                readings = dict.fromkeys([seg.text, seg.text.translate(_DASH_TRANSLATION)])
                for search, kind, label in searches:
                    for text in readings:
                        for match in search.finditer(text):
                            value = seg.text[match.start():match.end()]
                            if not value.strip() or rules.kept(value):
                                continue
                            words = _span(seg, *match.span())
                            if not words:
                                continue
                            box = _bounds(words, page.width, page.height)
                            key = (page.index, value.casefold().translate(_DASH_TRANSLATION), box)
                            found.setdefault(key, Finding(page.index, kind, label, (box,), value,
                                                          review=any(w.ink for w in words)))
    return list(found.values())


def complete(found: list[Finding], pages: list[Page], *, rules: redact.Rules | None = None) -> list[Finding]:
    labels = None if rules is None else [library.label(name) for name in rules.labels]
    if rules is not None:
        found = [item for item in found if _selected_label(item, labels) and not rules.kept(item.value)]
    with_legacy = list(found)
    if labels is None or labels:
        for page in pages:
            terms = _legacy_terms(page, labels)
            if rules is not None:
                terms = {value: kind for value, kind in terms.items() if not rules.kept(value)}
            with_legacy.extend(repeats(with_legacy, [page], terms, legacy=True))
    if rules is not None:
        seen = {(item.page, item.boxes) for item in with_legacy}
        with_legacy.extend(item for item in _rule_matches(pages, rules) if (item.page, item.boxes) not in seen)
        return with_legacy
    return with_legacy + repeats(with_legacy, pages, terms_for(with_legacy))


def preview(path: Path, index: int) -> bytes:
    """Render a local PNG in the same visible orientation as the review coordinates."""
    if path.suffix.lower() in IMAGE_SUFFIXES:
        with Image.open(path) as img:
            img.seek(index)
            image = img.convert("RGB")
            image.thumbnail((1800, 1800))
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            return buf.getvalue()
    with document(path) as doc:
        page = doc[index]
        scale = min(2.0, 1800 / max(page.rect.width, page.rect.height))
        return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png")
