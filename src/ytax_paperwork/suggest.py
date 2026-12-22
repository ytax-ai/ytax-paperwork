# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Identifiers worth redacting, found in a person's own documents — suggestions, never a promise
that nothing else identifies them.

Form-agnostic, like the rest of ytax-paperwork: it reads the page's printed captions, not a form's
layout. Two ways in:

- a CAPTION that names an identifier (a name, an address, a social security or identification
  number, a TIN, an account or control number, a telephone, an e-mail) suggests the lines printed
  under it in its own column, down to the next caption; a date of birth's caption, the date
  nearest it in its column, above or below (a form prints its caption under the boxes), or after
  it on its line;
- a SHAPE: a dashed or masked social security number, an employer identification number, a
  telephone number or an e-mail address, wherever it is printed.

Never suggested: an amount (whole dollars too), a date (but one printed for a date of birth's caption), a ZIP code alone (one printed under a ZIP code's caption is),
a short code, a table's heading or a form line's caption — removing those would remove
figures the return needs (and a broad pattern for them removes unrelated figures too). A
suggestion is a literal found in the document, with the variants it is also likely written as
(`900280013`, `XXX-XX-0013`, `Sample, Jordan`); a person ticks what goes into the rules.
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from pathlib import Path

from . import library
from .layout import FIGURE, GUTTER, Segment, _lines, _segments
from .words import OcrDamaged, Page, iter_pages

_ID_CAPTION = library.ANY_LABEL
_BOX_CAPTION = re.compile(r"^(?:(?:box|line)\s+)?(?:\d{1,2}[a-z]?|[a-z](?:/[a-z])?)[.:]?\s+\S", re.IGNORECASE)
# a statement's line with leaders to its amount ("8. Net short-term capital gain (loss) ~~~~ 8.")
_LEADERS = re.compile(r"[~.·_]{4,}|(?:\.\s){3,}")
# a street address starts with a number, like a box caption: its street word or its `, ST 12345`
# tells it apart
_ADDRESS = re.compile(r"^\d+[A-Za-z]?\s+\S.*(\b(street|st|avenue|ave|road|rd|lane|ln|drive|dr|"
                      r"boulevard|blvd|court|ct|way|place|pl|parkway|pkwy|highway|hwy|circle|cir|"
                      r"terrace|ter|trail|square|sq|suite|ste|apt|unit|floor|box)\b\.?|,\s*[A-Z]{2}\s+\d{5})",
                      re.IGNORECASE)
# an amount: a printed figure (whole dollars too: a return prints `1,250` and `-4,800`), with a
# space after its `$`, or a whole number with a sign or in parentheses (`-4800`, `(4800)`) — an
# identifier is never printed signed (seen 2026-11-03: whole-dollar figures suggested as ID numbers)
_SIGNED = re.compile(r"^\(?-\$?\s?\d+\)?$|^\(\$?\s?[\d,]*\d\)$")


def _amount(text: str) -> bool:
    t = text.strip()
    return bool(FIGURE.match(t) or FIGURE.match(t.replace("$ ", "$")) or _SIGNED.match(t))


_DATE = re.compile(r"^\d{1,2}[/-]\d{1,2}[/-]\d{2,4}$")
_ZIP = re.compile(r"^\d{5}(-\d{4})?$")
# a date of birth as printed: 04/12/1980, 4-12-80, `04 12 1980` one part to a box, 04121980
_BIRTH = re.compile(r"^(\d{1,2})\s*[/.\- ]\s*(\d{1,2})\s*[/.\- ]\s*(\d{4}|\d{2})$|^(\d{2})(\d{2})((?:19|20)\d{2})$")
_YOURS = re.compile(r"employee|recipient|partner\b|partner's|shareholder|beneficiary|borrower|"
                    r"student|winner|your|taxpayer|account holder|participant", re.IGNORECASE)
_THEIRS = re.compile(r"employer|payer|partnership|corporation|estate|trust|lender|filer|"
                     r"issuer|institution|trustee|plan|preparer|firm|\bentit(y|ies)\b", re.IGNORECASE)
_ZIP_CAPTION = re.compile(r"\bzip code\b", re.IGNORECASE)
# a caption with "name" in it that names no person: a foreign address's country
_NO_PERSON = re.compile(r"\bcountry name\b", re.IGNORECASE)
# a caption's first sentence: "Home address (number and street). If you have a P.O. box, see
# instructions." is a caption followed by its instruction
_FIRST_SENTENCE = re.compile(r"(?<=[a-z)])\.\s+(?=[A-Z])")
# a sentence, not a caption or a value: a form's printed instructions name the same things
# ("…includes the name, SSN, date of birth…") and their lines run on under them. Two or more of
# these words in one line is a sentence; a caption is a list ("PAYER'S name, street address, city
# or town, … and telephone no.") and a value a name, an address or a number.
_SENTENCE = frozenset("""the is are was were be been if you will would may must not only to with an
    for each this that which these those it its shows show enter includes include see when can has
    have do does did any such than also""".split())
_VALUE_SENTENCE = _SENTENCE | frozenset("of and or on in your by from as at".split())
# what the form itself prints, never a person's: its name and revision, catalog number, web
# address, part headings, month columns, a caption that ends a column, and the envelope's notice
# ("IMPORTANT TAX INFORMATION ENCLOSED")
_FURNITURE = re.compile(r"important tax (information|document|return document)|tax (information|documents?) enclosed|"
                        r"do not (discard|destroy)|keep for your records|for recipient|this is important tax|"
                        r"^(form \S+|cat\. no\.|omb no\.|www\.|irs\.gov|part [ivx]+\b|department of the treasury|"
                        r"internal revenue service|(jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)\.?$)|"
                        r"(\bnumber|\bno\.|\(see instr(uctions|\.)\))$", re.IGNORECASE)
# a worksheet's column heading or a form line's caption, never a value: every word of it is one a
# tax table prints (`Description`, `Current year`, `Amount`, `Ordinary business income (loss)`).
# In a table, a caption's column runs down through these; one ends the column (seen 2026-11-03:
# a K-1 summary's headings and row captions taken as names under `Entity Name`).
_TABLE_WORDS = frozenset("""amount amounts description descriptions current prior year years
    beginning end ending total totals subtotal balance balances income loss losses gain gains
    deduction deductions credit credits basis carryover carryovers carryforward carryforwards
    carryback allowed disallowed unallowed allowable ordinary business net rental real estate other
    interest dividend dividends royalty royalties capital section passive nonpassive activity
    activities line lines schedule worksheet form page tax taxable adjusted adjustment adjustments
    short long term guaranteed payment payments distribution distributions contribution
    contributions withdrawal withdrawals increase increases decrease decreases column code codes
    box type category share percentage expense expenses depreciation amortization depletion
    portfolio qualified unrecaptured collectibles self employment earnings investment
    nondeductible deductible limitation limited at risk suspended operating federal state
    of and or from to for in on the a an""".split())
_TABLE_ARTICLES = frozenset("of and or from to for in on the a an".split())


def _table_heading(text: str) -> bool:
    words = [w.lower().strip("'’") for w in _words(text)]
    return (bool(words) and all(w in _TABLE_WORDS for w in words)
            and not all(w in _TABLE_ARTICLES for w in words))


_COMPANY = re.compile(r"\b(inc|llc|llp|lp|corp|co|company|bank|savings|federal|credit union|"
                      r"trust|fund|group|associates|partners|brothers)\b\.?", re.IGNORECASE)

_SHAPE_KIND = {"ssn": "ID number", "ssn-masked": "ID number", "ein": "ID number",
               "telephone": "telephone", "email": "e-mail"}
# (kind, pattern, the library pattern's id): every shape Find more to hide looks for
SHAPES = tuple((_SHAPE_KIND[p["id"]], re.compile(p["regex"]), p["id"]) for p in library.FIND_SHAPES)


@dataclass
class Suggestion:
    value: str
    kind: str                  # "ID number", "name or address", "account number", ...
    whose: str                 # "yours", "the payer's", or "" when the caption does not say
    caption: str               # the printed caption (or shape) it was found by
    rule: str = ""             # the library rule that found it: "label:<id>" or "pattern:<id>"
    files: list[str] = field(default_factory=list)
    variants: list[str] = field(default_factory=list)
    places: list[dict] = field(default_factory=list)


def _kind(caption: str) -> str:
    c = caption.lower()
    if "account" in c or "control" in c:
        return "account number"
    if re.search(r"social security|identification|\b(tin|ssn|ein|itin)\b|id (number|no)", c):
        return "ID number"
    if "phone" in c:
        return "telephone"
    if "mail" in c:
        return "e-mail"
    return "name or address"


def _whose(caption: str) -> str:
    if _YOURS.search(caption):
        return "yours"
    if _THEIRS.search(caption):
        return "the payer's"
    return ""


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z][A-Za-z'’]*", text)


def _sentence_caption(text: str) -> bool:
    """An identifier word inside a sentence of the instructions, not a caption."""
    return sum(w.lower() in _SENTENCE for w in _words(text)) >= 2


def _sentence_value(text: str) -> bool:
    """A line of running text: two of the sentence words in four or more, a line that starts in
    lower case with no digit or @ (a sentence's continuation: "more months."), or a long line."""
    t = text.strip()
    words = _words(t)
    if "@" in t:
        return False
    if t[:1].islower() and not any(ch.isdigit() for ch in t):
        return True
    if len(words) >= 4 and sum(w.lower() in _VALUE_SENTENCE for w in words) >= 2:
        return True
    return len(words) >= 10


def _is_caption(text: str) -> bool:
    # "12 Street address (including room or suite no.)" starts like an address; it names one
    if _ADDRESS.match(text) and not re.search(r"\b(address|name)\b", text, re.IGNORECASE):
        return False
    return bool(_ID_CAPTION.search(text) or _BOX_CAPTION.match(text) or text.rstrip().endswith(":"))


def _is_value(text: str) -> bool:
    t = text.strip()
    if len(t) < 3 or _amount(t) or _DATE.match(t) or _ZIP.match(t):
        return False
    if t.startswith("(") and t.endswith(")"):          # "(none checked)", "(synthetic)"
        return False
    if _FURNITURE.search(t):
        return False
    return any(ch.isalnum() for ch in t)


def _birth_parts(value: str) -> tuple[str, str, str] | None:
    """A date of birth's month, day and year as printed, or None: not a date."""
    m = _BIRTH.match(value.strip())
    if not m:
        return None
    month, day, year = m.group(1, 2, 3) if m.group(1) else m.group(4, 5, 6)
    return (month, day, year) if 1 <= int(month) <= 12 and 1 <= int(day) <= 31 else None


def date_forms(value: str) -> list[str]:
    """The other ways a date with a four-digit year is written (`variants`); none for anything
    else."""
    parts = _birth_parts(value)
    return variants(value, "date of birth") if parts and len(parts[2]) == 4 else []


def variants(value: str, kind: str) -> list[str]:
    """Other ways the same identifier is likely printed."""
    out: list[str] = []
    parts = _birth_parts(value) if kind == "date of birth" else None
    if parts:
        month, day, year = parts
        for m, d in ((month.zfill(2), day.zfill(2)), (str(int(month)), str(int(day)))):
            out += [f"{m}/{d}/{year}", f"{m}-{d}-{year}", f"{m} {d} {year}"]
        if len(year) == 4:
            out.append(f"{month.zfill(2)}{day.zfill(2)}{year}")
    digits = re.sub(r"\D", "", value)
    if kind == "ID number" and re.fullmatch(r"[\d-]+", value) and len(digits) == 9:
        out.append(digits)
        if value == digits:                  # printed one to a box: elsewhere with its dashes
            out += [f"{digits[:3]}-{digits[3:5]}-{digits[5:]}", f"{digits[:2]}-{digits[2:]}"]
        if re.fullmatch(r"\d{3}-\d{2}-\d{4}|\d{9}", value):
            out += [f"XXX-XX-{digits[-4:]}", f"***-**-{digits[-4:]}"]
    if kind == "account number" and digits and digits != value:
        out.append(digits)
    if kind == "name or address":
        words = value.split()
        if (2 <= len(words) <= 3 and all(w.replace("-", "").replace("'", "").isalpha() for w in words)
                and not _COMPANY.search(value)):
            out += [f"{words[-1]}, {' '.join(words[:-1])}", f"{words[-1]} {' '.join(words[:-1])}"]
        if "," in value and re.match(r"^\d", value):
            out.append(value.split(",")[0].strip())        # the street alone
    return [v for v in dict.fromkeys(out) if v != value]


def _fits(value: str, kind: str) -> bool:
    """A number's caption suggests only a number: at least four digits (a masked one keeps its
    last four), with at most a few words beside them ("Acct 1234-5678"). An e-mail's caption
    suggests only an address. A name's or an address's caption takes the text as printed."""
    if kind in ("ID number", "account number", "telephone"):
        return sum(ch.isdigit() for ch in value) >= 4 and len(_words(value)) <= 3
    if kind == "e-mail":
        return "@" in value
    return True


def page_suggestions(page: Page, labels: list[dict] | None = None) -> list[Suggestion]:
    """What `page` suggests: the values printed for an identifier's caption, and every text of an
    identifier's shape. With `labels` (from `library.label`), only the values printed for the
    captions those name, none of them a payer's: what a label rule hides."""
    lines = _lines(page.words)
    if not lines:
        return []
    line_h = statistics.median(w.bottom - w.top for w in page.words) or 8.0
    segs = [s for i, line in enumerate(lines) for s in _segments(line, i, page.width)]
    found: list[Suggestion] = []

    def named(text: str) -> dict | None:
        if labels is None:
            return library.label_of(text) if _ID_CAPTION.search(text) else None
        return next((lab for lab in labels if lab["compiled"].search(text)), None)

    for cap in segs:
        lab = named(cap.text)
        if (lab is None or _amount(cap.text) or _NO_PERSON.search(cap.text)
                or _sentence_caption(_FIRST_SENTENCE.split(cap.text)[0])):
            continue
        if labels is not None and _whose(cap.text) == "the payer's":
            continue
        if lab["id"] == "birth-date":
            continue                         # `_births`, below
        kind, whose, rule = _kind(cap.text), _whose(cap.text), "label:" + lab["id"]
        for value in _beside(cap, lab, kind, segs):
            found.append(Suggestion(value, kind, whose, cap.text.strip(), rule))
        last = cap
        for seg in sorted((s for s in segs if s.top > cap.top + line_h / 2), key=lambda s: s.top):
            in_column = seg.x0 >= cap.x0 - GUTTER and seg.x0 < cap.x1 + GUTTER and seg.x0 < cap.reach
            if not in_column:
                continue
            if (seg.top - last.bottom > 2.5 * line_h or _is_caption(seg.text) or _sentence_value(seg.text)
                    or _FURNITURE.search(seg.text.strip()) or _table_heading(seg.text)):
                break
            if _LEADERS.search(seg.text):
                break
            zip_code = _ZIP_CAPTION.search(cap.text) and _ZIP.match(seg.text.strip())
            if (_is_value(seg.text) or zip_code) and _fits(seg.text, kind):
                found.append(Suggestion(seg.text.strip(), kind, whose, cap.text.strip(), rule))
            last = seg

    if labels is None or any(lab["id"] == "birth-date" or _BIRTH_CAPTION.search(lab["name"]) for lab in labels):
        found += _births(segs, line_h)
    if labels is None or any(lab["id"] in ("ssn", "id-number") for lab in labels):
        for digits in _one_to_a_box(page):
            found.append(Suggestion(digits, "ID number", "", "nine digits, one to a box", "pattern:nine-digits"))
    if labels is not None:
        return found
    for seg in segs:
        for kind, shape, pid in SHAPES:
            for m in shape.finditer(seg.text):
                found.append(Suggestion(m.group(0), kind, "", f"shaped like {'an' if kind[0] in 'aeiou' else 'a'} {kind}",
                                        "pattern:" + pid))
    return found


def _one_to_a_box(page: Page) -> list[str]:
    """Nine digits printed one to a box along a row (a fillable form's comb field for an SSN or
    an EIN), each digit a word of its own."""
    rows: dict[int, list] = {}
    for w in page.words:
        if len(w.text) == 1 and w.text.isdigit():
            rows.setdefault(round(w.bottom), []).append(w)
    out = []
    for row in rows.values():
        row.sort(key=lambda w: w.x0)
        run = row[:1]
        for w in row[1:] + [None]:
            if w is not None and w.x0 - run[-1].x1 <= 15:
                run.append(w)
                continue
            if len(run) == 9:
                out.append("".join(x.text for x in run))
            run = [w]
    return out


_NUMBER_KINDS = ("ID number", "account number", "telephone", "e-mail")
_LEAD = re.compile(r"^[\s.:#\-–]+")


def _beside(cap: Segment, lab: dict, kind: str, segs: list[Segment]) -> list[str]:
    """A value printed on its caption's own line: after a colon ("Name: Jordan Sample"), and for
    a number or an e-mail address also right after the caption ("Account No. 1234-5678") or in
    the next run of text beside it."""
    def ok(text: str) -> bool:
        return (_is_value(text) and _fits(text, kind) and not _ID_CAPTION.search(text)
                and not _table_heading(text))
    after = re.search(r":\s*(\S.*)$", cap.text)
    if after:
        return [after.group(1).strip()] if ok(after.group(1)) else []
    if kind not in _NUMBER_KINDS:
        return []
    m = re.search(lab["regex"], cap.text, re.IGNORECASE)
    rest = _LEAD.sub("", cap.text[m.end():]) if m else ""
    if rest:
        return [rest.strip()] if ok(rest) else []
    right = sorted((t for t in segs if t.line == cap.line and t.x0 > cap.x1), key=lambda t: t.x0)
    if right and right[0].x0 - cap.x1 < 12 * GUTTER and ok(right[0].text):
        return [right[0].text.strip()]
    return []


_BIRTH_CAPTION = re.compile(r"date of birth|birth ?date|\bdob\b", re.IGNORECASE)
_OWNER = re.compile(r"(?:'|’)s$|^(?:your|taxpayer|spouse)$", re.IGNORECASE)


def _birth_caption(seg: Segment) -> Segment | None:
    """A date of birth's caption, cut out of a run of text that holds others ("Spouse's Social
    Security Number Spouse's Date of Birth"): its owner's word, the caption and a bracketed
    format after it ("(MM/DD/YYYY)")."""
    m = _BIRTH_CAPTION.search(seg.text)
    if not m:
        return None
    words = seg.words
    i, j = seg.text[:m.start()].count(" "), seg.text[:m.end()].count(" ")
    if i and _OWNER.search(words[i - 1].text):
        i -= 1
    if j + 1 < len(words) and words[j + 1].text.startswith("("):
        j += 1
    return Segment(words[i:j + 1], seg.line)


def _runs(row: list[Segment]) -> list[tuple[str, float]]:
    """Each run of one to three neighbouring segments of a row, as text, with its left edge: a
    date printed one part to a box is three segments."""
    row = sorted(row, key=lambda t: t.x0)
    return [(" ".join(t.text for t in row[k:k + n]).strip(), row[k].x0)
            for k in range(len(row)) for n in (1, 2, 3) if k + n <= len(row)]


def _births(segs: list[Segment], line_h: float) -> list[Suggestion]:
    """The dates printed for dates of birth's captions: after a caption's colon, or in its column
    a line or two above or below it (a form prints its caption under the boxes), or after it on
    its own line. A date near two captions is the nearer one's on the side the page prints its
    dates; every date found is suggested. (Seen 2026-11-05: a return printed `MM DD YYYY` one part
    to a box over "Your Date of Birth (MM/DD/YYYY)" and over "Spouse's Date of Birth", and eight
    digits under "Your date of birth (mmddyyyy)".)"""
    pairs = [(seg, _birth_caption(seg)) for seg in segs]
    caps = [(seg, cap) for seg, cap in pairs if cap is not None and not _sentence_caption(cap.text)]
    found: list[Suggestion] = []
    near: dict[int, list] = {k: [] for k in range(len(caps))}
    for k, (seg, cap) in enumerate(caps):
        middle = (cap.top + cap.bottom) / 2
        # "Date of birth: 4/12/1980": the date, its first one to three words after the colon
        rest = seg.text[seg.text.index(cap.text) + len(cap.text):]
        if cap.text.endswith(":") or rest.lstrip().startswith(":"):
            words = rest.lstrip(" :").split()
            value = next((v for v in (" ".join(words[:n]) for n in (3, 2, 1)) if _birth_parts(v)), None)
            if value:
                found.append(Suggestion(value, "date of birth", _whose(cap.text), cap.text, "label:birth-date"))
            continue
        rows: dict[int, list[Segment]] = {}
        for t in segs:
            centre = (t.x0 + t.x1) / 2
            if t.line == cap.line:
                if cap.x1 < t.x0 < cap.x1 + 12 * GUTTER:
                    rows.setdefault(t.line, []).append(t)
            elif (cap.x0 - GUTTER <= centre <= cap.x1 + GUTTER
                  and abs((t.top + t.bottom) / 2 - middle) <= 2.5 * line_h):
                rows.setdefault(t.line, []).append(t)
        for line, row in rows.items():
            centre = (row[0].top + row[0].bottom) / 2
            side = "beside" if line == cap.line else "above" if centre < middle else "below"
            for text, x0 in _runs(row):
                if _birth_parts(text):
                    near[k].append((0.0 if side == "beside" else abs(centre - middle), side, (line, text, x0)))
    # a form prints its captions on one side of their boxes: a caption with dates on one side
    # only tells which (seen: halfway between two captions, a date was nearer the other's)
    one_side = {next(iter(sides)) for sides in ({c[1] for c in got} - {"beside"} for got in near.values())
                if len(sides) == 1}
    side = next(iter(one_side)) if len(one_side) == 1 else None
    # each date is the caption's that sees it on that side, the nearest; else the nearest's
    nearest: dict[tuple, tuple[bool, float, int]] = {}
    for k, got in near.items():
        for far, where, key in got:
            rank = (side is not None and where not in (side, "beside"), far, k)
            if rank < nearest.get(key, (True, float("inf"), 0)):
                nearest[key] = rank
    for (_, text, _), (_, _, k) in nearest.items():
        cap = caps[k][1]
        found.append(Suggestion(text, "date of birth", _whose(cap.text), cap.text, "label:birth-date"))
    return found


def labelled(pages: list[Page], labels: list[dict]) -> list[str]:
    """What label rules hide in a document's `pages`: every value printed for a caption one of
    `labels` names, with the other ways it is likely written."""
    out: list[str] = []
    for page in pages:
        for s in page_suggestions(page, labels):
            out += [s.value] + variants(s.value, s.kind)
    return list(dict.fromkeys(out))


def _selected_suggestions(path: Path, ocr: str, rules, name: str, *, locate: bool) -> list[Suggestion]:
    from . import detection, redact

    labels = [library.label(label) for label in rules.labels]
    digest = redact._digest(path) if locate else ""
    _, pages = detection.read_document(path, include_ocr=ocr != "never", always_ocr=ocr == "always")
    named = {p["regex"]: p["id"] for p in library.PATTERNS}
    kinds = {"Tax ID": "ID number", "Telephone": "telephone", "Email": "e-mail",
             "Account number": "account number", "Pattern": "pattern"}
    mine = []
    for page in pages:
        values = [s for s in page_suggestions(page, labels)
                  if s.rule.startswith("label:") and (s.rule != "label:name"
                      or detection._personal_name_field(s.caption, s.value))] if labels else []
        if locate and values:
            matches = detection._rule_matches([page], redact.Rules([s.value for s in values], []))
            boxes = {}
            for match in matches:
                boxes.setdefault(redact.fold(match.value), []).extend(match.boxes)
            for item in values:
                if areas := boxes.get(redact.fold(item.value)):
                    item.places.append({"file": name, "page": page.index, "boxes": areas, "sha256": digest})
        mine.extend(values)
    for source in rules.sources:
        for item in detection._rule_matches(pages, redact.Rules([], [source])):
            pid = named.get(source, "own")
            caption = next((p["name"] for p in library.PATTERNS if p["id"] == pid), "Your regular expression")
            places = [{"file": name, "page": item.page, "boxes": item.boxes, "sha256": digest}] if locate else []
            mine.append(Suggestion(item.value, kinds[item.kind], "", caption, "pattern:" + pid, places=places))
    if locate and redact._digest(path) != digest:
        raise ValueError("The original changed while it was read.")
    return mine


def suggest(paths: list[Path], ocr: str = "auto", on_file=None, skipped: list | None = None, *,
            rules=None, folder: Path | None = None, locate: bool = False) -> list[Suggestion]:
    """Every suggestion in `paths`, one per value (the first caption that found it), with the
    files it was found in and its variants. `on_file(done, of, path)` is called before each file
    is read. With `skipped` given, a file that cannot be read is named there and the rest are
    still read; without it, the error is raised."""
    if rules is not None and not (rules.labels or rules.patterns):
        return []
    merged: dict[str, Suggestion] = {}
    paths = list(paths)
    for done, path in enumerate(paths):
        if on_file is not None:
            on_file(done, len(paths), Path(path))
        path = Path(path)
        name = path.relative_to(folder / "originals").as_posix() if folder is not None else path.name
        try:
            # A file that fails part-way suggests nothing.
            if folder is not None and not path.resolve().is_relative_to((folder / "originals").resolve()):
                raise ValueError("The original is outside the working folder.")
            mine = (_selected_suggestions(path, ocr, rules, name, locate=locate) if rules is not None
                    else [s for page in _read(path, ocr) for s in page_suggestions(page)])
        except OcrDamaged:
            raise                                # every scan would fail, and none for its own sake
        except Exception:
            if skipped is None:
                raise
            skipped.append(name)
            continue
        for s in mine:
            key = s.value.casefold()
            held = merged.get(key)
            if held is None or (held.caption.startswith("shaped") and not s.caption.startswith("shaped")):
                if held:
                    s.files = held.files
                    s.places = held.places + s.places
                merged[key] = held = s
            elif held is not s:
                held.places.extend(s.places)
            if name not in held.files:
                held.files.append(name)
    for s in merged.values():
        s.variants = variants(s.value, s.kind)
        pages = {}
        for place in s.places:
            key = place["file"], place["page"]
            group = pages.setdefault(key, dict(place, boxes=[]))
            for box in place["boxes"]:
                if box not in group["boxes"]:
                    group["boxes"].append(box)
        s.places = [pages[key] for key in sorted(pages)]
    return list(merged.values())


def _read(path: Path, ocr: str):
    """A document's pages, one at a time; a fillable form's with what its fields hold, as the
    redaction reads it."""
    from . import redact
    if not redact.is_form(path):
        yield from iter_pages(path, ocr=ocr)
        return
    import tempfile
    with tempfile.TemporaryDirectory(prefix="ytax-paperwork-") as tmp:
        flat = Path(tmp) / "flattened.pdf"
        try:
            redact.flatten(path, flat)
        except redact.ReviewRequired:
            yield from iter_pages(path, ocr=ocr)    # an XFA form: its pages' own text is still read
            return
        yield from iter_pages(flat, ocr=ocr)


def covered(value: str, literals: list[str], patterns: list[re.Pattern]) -> bool:
    """Whether the rules already redact the whole of `value`: a literal equal to it, or a pattern
    matching all of it. A rule that is only PART of it (`17 Example Lane` of the full address)
    leaves the rest printed, so it does not count."""
    v = value.casefold()
    return any(lit.casefold() == v for lit in literals) or any(p.fullmatch(value) for p in patterns)
