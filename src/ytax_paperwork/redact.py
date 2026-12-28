# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Local, text-preserving redaction of a person's own tax documents. NOT a complete PII detector.

Adopted from a PyMuPDF redaction starter script (`batch_redact.py`): the same rules
file shape (`pii-rules.json`: `configured`, `literals`, `patterns`), the same refusals and the same
post-save re-check. What is added is what a page that reruns over one working folder needs:

- `redact_folder` reads every file in `<folder>/originals/` (never changed) and writes the redacted
  copy into `<folder>/redacted/`: what may be given to an AI assistant. Every copy is a PDF.
  A text PDF has the matching text removed in place; a scan or a photo (a page with no text layer,
  or an image file) becomes a PDF of its pages as pictures, with each match painted out of the
  picture (`redact_scan`). A Markdown transcription is made later, by whoever reads the copy.
- A picture in a text PDF (a logo, a signature, a scanned part) is read by OCR (`picture_plan`):
  where a rule matches it is painted black; a picture OCR reads no words in is taken out of the
  copy; one whose words match nothing is kept and named for the person to look at.
- A copy is named after its original with every rule match in the name replaced, since a file
  name can carry a name or an account number.
- A text PDF in which a rule still matches after redaction is kept, with each page and what still
  matches there named, the string or match and its kind of rule (`still_matching`), for the
  person to look at before it is shared; so is each string printed beside a figure: hidden whole,
  kept off a figure on the line above or below (`partly_hidden`) or, on its own line, hidden with
  the figure (`figures_taken`). Both are in the private report and on the person's own page only. What is left in the file's structure, a picture or a scan's copy
  is still refused: the person could not see it to look at.
- A text PDF in which no rule matches (`NothingMatched`), read by its text layer and read again
  another way (`other_reading`), is copied over unchanged, so `redacted/` holds every document,
  and named for the person to read. A scan or a photo no rule matches in is not: what OCR reads
  can miss a name, so it is left for the person to look at. One ytax-paperwork could not read or
  redact is never copied: what is in it was not checked.
- A rerun replaces only a file ytax-paperwork itself wrote there (its digest is in the private report);
  a file the person put in `redacted/` is never touched.
- The private report, `PRIVATE-redaction-report.json`, sits in the working folder, never in
  `redacted/`: it names the originals.

Uses ONLY the rules: literals, regex patterns, and labels (the values printed for a caption that
names an identifier, `library.LABELS`), each label read per document into literals before it is
redacted (`Rules.for_pages`), less the strings in `keep` (unticked on the page: left printed
though a label or pattern finds them). A fillable form is flattened first
(its fields become page text) and a tagged PDF's tags are taken off; refuses encrypted, XFA and
layered PDFs. Every produced file needs a person's review before it is shared.
"""
from __future__ import annotations

import functools
import hashlib
import io
import itertools
import json
import re
import shutil
import unicodedata
from pathlib import Path

import pymupdf

from .layout import FIGURE
from .words import OcrDamaged

RULES_NAME = "pii-rules.json"
REPORT_NAME = "PRIVATE-redaction-report.json"
ORIGINALS = "originals"
REDACTED = "redacted"
MARK = "REDACTED"                         # what a redacted value reads as in a name or Markdown
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
SUFFIXES = {".pdf"} | IMAGE_SUFFIXES


class ReviewRequired(Exception):
    """A file needs a different workflow before it can be processed."""


class Unhidden(ReviewRequired):
    """A rule matches in a file and could not be hidden."""


class NothingMatched(ReviewRequired):
    """A file read whole in which no rule matches: the only kind copied over unchanged."""


class Rules:
    """The literals, compiled patterns and labels of a rules file, and `keep`: strings the person
    unticked, never hidden though a label or a pattern finds them. A kept string is a WHOLE value
    (any letter case), as `suggest.covered` counts one: a match equal to it is left printed, and
    nothing longer or shorter is."""

    def __init__(self, literals: list[str], patterns: list[str], labels: list[str] = (),
                 keep: list[str] = (), found: list[str] = (), blackout_pictures: bool = False):
        # `blackout_unreadable_pictures` in the rules file: a picture OCR reads no words in is
        # taken out whole (its object, not only blanked where it is drawn) and its place covered
        # black
        self.blackout_pictures = blackout_pictures
        self.keep = list(dict.fromkeys(keep))
        self._kept = {fold(k).strip() for k in self.keep}
        self.literals = [x for x in dict.fromkeys(literals) if not self.kept(x)]
        # a date of yours is hidden however it is written (seen 2026-11-05: a date of birth in the
        # person's strings as eight digits, printed elsewhere `MM DD YYYY`, one part to a box)
        from .suggest import date_forms
        self.literals = [x for x in dict.fromkeys(self.literals + [v for x in self.literals for v in date_forms(x)])
                         if not self.kept(x)]
        self.found = set(found)          # the literals a label found, not the person's own
        self.sources = list(dict.fromkeys(patterns))
        self.patterns = [re.compile(x, re.IGNORECASE) for x in self.sources]
        self.labels = list(dict.fromkeys(labels))

    def kept(self, value: str) -> bool:
        """A string the person unticked, however it is printed (`fold`)."""
        return fold(value).strip() in self._kept

    def matches(self, text: str):
        """Every pattern's matches in `text`, but a kept string."""
        for pattern in self.patterns:
            for match in pattern.finditer(text):
                if not self.kept(match.group(0)):
                    yield match

    def sub(self, pattern: re.Pattern, text: str) -> tuple[str, int]:
        """`pattern`'s matches in `text` replaced by `MARK`, but a kept string; (text, count)."""
        count = 0

        def mark(match):
            nonlocal count
            if self.kept(match.group(0)):
                return match.group(0)
            count += 1
            return MARK
        return pattern.sub(mark, text), count

    def __bool__(self) -> bool:
        return bool(self.literals or self.patterns or self.labels)

    def for_pages(self, pages: list) -> "Rules":
        """These rules for one document read as `pages` (`words.Page`): each label's values in
        it added to the literals, so the rest of the redaction sees strings and patterns only."""
        if not self.labels:
            return self
        from .library import label
        from .suggest import labelled
        found = [v for v in labelled(pages, [label(x) for x in self.labels]) if v.strip()]
        own = {x.casefold() for x in self.literals}
        return Rules(self.literals + found, self.sources, keep=self.keep,
                     found=[v for v in found if v.casefold() not in own],
                     blackout_pictures=self.blackout_pictures)

    def left_on(self, page, over: tuple = (None, None)) -> list[dict]:
        """What the rules match on `page`, each `{"text", "rule"}`: the string or the match, and
        its kind of rule (a pattern by its name on the page, one of the person's strings or
        regular expressions, or what a label found). For the person's own page and the private
        report only."""
        from .library import PATTERNS
        named = {p["regex"]: p["name"] for p in PATTERNS}
        # read apart from how `find_terms` places them: every string found anywhere in the
        # page's text (`occurs`), but a short word inside a longer one and a short number that is
        # not an identifier's
        text = _Text(page, over)
        left = [{"text": term, "rule": "What a label found" if term in self.found else "A string of your own"}
                for term in self.literals if self.left_of(text, term)]
        for p in self.patterns:
            # the page's text as printed, then as `fold` reads it (a dash of another kind, a mark
            # that prints nothing inside the match)
            for m in [*p.finditer(text.plain), *p.finditer(text.folded.text)]:
                if not self.kept(m.group(0)):
                    left.append({"text": m.group(0), "rule": named.get(p.pattern, "A regular expression of your own")})
        return list({(fold(x["text"]), x["rule"]): x for x in left}.values())


    def left_of(self, text: "_Text", term: str) -> bool:
        """Whether `term` is still printed on the page read as `text` (`left_on`)."""
        if numeric(term):
            return bool(_literal_places(text, self, [term]))
        if word_bound(term):
            return (any(_word_stands(e["before"], e["inner"], e["after"]) for e in _plain_places(text.plain, term))
                    or bool(text.loose(term, False)))
        return occurs(text, term) or bool(text.loose(term)) or bool(text.completed(term))

    def occur_on(self, page, over: tuple = (None, None)) -> bool:
        """Whether a literal or a pattern is found anywhere in `page`'s text, inside a longer
        word or number too."""
        text = _Text(page, over)
        return (any(occurs(text, t) or text.loose(t) or text.completed(t) for t in self.literals)
                or any(True for _ in self.matches(text.plain)) or any(True for _ in self.matches(text.folded.text)))


def occurs(text: "_Text", term: str) -> bool:
    """`term` anywhere in the page's text, any letter case, any spacing; a nine-digit number
    with its digits run together or spaced too, or one character to a box."""
    if _plain_places(text.plain, term) or one_to_a_box(text.page, term, text.words):
        return True
    digits = re.sub(r"\D", "", term)
    return bool(re.fullmatch(r"[\d\s-]+", term) and len(digits) == 9
                and digits in re.sub(r"[\s-]", "", text.plain))


def parse_rules(data: dict, require_configured: bool = True, *, allow_empty: bool = False) -> Rules:
    if not isinstance(data, dict):
        raise ValueError("The rules must be a JSON object.")
    if require_configured and data.get("configured") is not True:
        raise ValueError("Edit the rules file, then set configured to true.")
    terms = data.get("literals", [])
    patterns = data.get("patterns", [])
    labels = data.get("labels", [])
    keep = data.get("keep", [])
    if not isinstance(terms, list) or not all(isinstance(x, str) and x.strip() for x in terms):
        raise ValueError("literals must be a list of nonempty strings.")
    if not isinstance(patterns, list) or not all(isinstance(x, str) and x for x in patterns):
        raise ValueError("patterns must be a list of nonempty regex strings.")
    if not isinstance(labels, list) or not all(isinstance(x, str) and x.strip() for x in labels):
        raise ValueError("labels must be a list of nonempty strings.")
    if not isinstance(keep, list) or not all(isinstance(x, str) and x.strip() for x in keep):
        raise ValueError("keep must be a list of nonempty strings.")
    blackout_pictures = data.get("blackout_unreadable_pictures", False)
    if not isinstance(blackout_pictures, bool):
        raise ValueError("blackout_unreadable_pictures must be true or false.")
    both = {t.strip().casefold() for t in terms} & {k.strip().casefold() for k in keep}
    if both:
        # hidden and not hidden at once: refused, never one of them guessed
        raise ValueError(f"{len(both)} string(s) are both in literals and in keep.")
    rules = Rules([t.strip() for t in terms], patterns, [x.strip() for x in labels], [k.strip() for k in keep],
                  blackout_pictures=blackout_pictures)
    if not rules and not allow_empty:
        raise ValueError("At least one literal, regex or label rule is required.")
    if any(p.search("") for p in rules.patterns):
        raise ValueError("Regex rules that match empty text are not supported.")
    return rules


def load_rules(path: Path, require_configured: bool = True) -> Rules:
    return parse_rules(json.loads(Path(path).read_text(encoding="utf-8-sig")), require_configured)


# a fillable form's comb field prints one character to a box (an SSN's nine digits): each a word
# of its own, a few points apart, which a text search does not join
_BOX_GAP = 15.0


def one_to_a_box(page, term: str, words: list | None = None) -> list:
    """Where `term` is printed one or two characters to a box along a row, its dashes and spaces
    aside: the boxes' rectangles, joined. `words`: the page's, when already read."""
    key = re.sub(r"[\s-]", "", term).casefold()
    if len(key) < 4:
        return []
    rows: dict[int, list] = {}
    for w in page.get_text("words") if words is None else words:
        if len(w[4]) <= 2:
            rows.setdefault(round(w[3]), []).append(w)
    out = []
    for row in rows.values():
        row.sort(key=lambda w: w[0])
        for i in range(len(row)):
            got, j = "", i
            while j < len(row) and len(got) < len(key):
                if j > i and row[j][0] - row[j - 1][2] > _BOX_GAP:
                    break
                got += row[j][4].replace("-", "").casefold()
                j += 1
            if got == key and j - i >= 2:
                out.append(pymupdf.Rect(row[i][0], min(w[1] for w in row[i:j]),
                                        row[j - 1][2], max(w[3] for w in row[i:j])))
    return out


# Where a rule's text is found, a search finds it anywhere in the page's text, inside a longer
# word or number too. Seen 2026-12-02, counted only: nearly every place hidden for no reason was
# one of two shapes, a 3-letter string inside longer words and a 2-digit one in amounts, dates
# and line numbers. Those two shapes alone are judged where they stand; every other literal and
# every pattern match is hidden wherever it is found, as before:
#
# - a SHORT WORD (`word_bound`: letters only, `SHORT_MAX` or fewer, in a script with upper and
#   lower case): hidden unless a letter runs on into it at either end (`Leeds` does not hold
#   `Lee`). A change from lower to upper case there (`NameLee`, `LeeSmith`), or the next letter
#   in another span of the page's text, is the start of another word: it is hidden;
# - a SHORT NUMBER (`numeric`: `NUMBER_MAX` digits or fewer): hidden only where no letter or
#   digit is beside it, it is not inside a longer number (`12` in `1,212.12`, `4/12/1980` or
#   `$12`) and it reads as an identifier (`in_context`): an identifier caption (`CAPTIONS`) on its
#   own line or just above it, or another string of the rules beside it. One a label found in
#   this document needs no caption: the label read it beside its own.
SHORT_MAX = 4
NUMBER_MAX = 2
_PLAIN = pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_PRESERVE_LIGATURES
_WORDS = pymupdf.TEXTFLAGS_WORDS & ~pymupdf.TEXT_PRESERVE_LIGATURES

# the captions an identifier is printed under or beside: every library label's caption
# (`library.LABELS`) and the parties a form names. A word of the page, any letter case, `'s` off.
CAPTIONS = frozenset({
    "name", "names", "address", "street", "apt", "city", "town", "zip",
    "social", "security", "ssn", "tin", "ein", "itin", "id", "identification",
    "account", "acct", "control", "telephone", "phone", "email", "mail", "birth", "dob",
    "recipient", "payer", "employee", "employer", "taxpayer", "spouse", "borrower", "lender",
    "student", "beneficiary", "owner", "member", "participant", "customer", "policyholder",
})
CONTEXT_ACROSS = 250.0      # points: how far along its line a caption may be from the place
CONTEXT_DOWN = 3.0          # in the place's heights: how far below its caption a place may be
_BESIDE = 2.0               # in the place's heights: how near another string of the rules
NUMBER_SEPARATORS = "-.,/"  # what a short number runs on past into a longer one (dates, amounts)


def numeric(term: str) -> bool:
    """A literal of `NUMBER_MAX` digits or fewer."""
    return term.strip().isdigit() and len(term.strip()) <= NUMBER_MAX


def word_bound(term: str) -> bool:
    """A literal of `SHORT_MAX` characters or fewer, letters (and `.`, `'`, `-`) only, every
    letter one with an upper and a lower case."""
    term = term.strip()
    return (len(term) <= SHORT_MAX and any(c.isalpha() for c in term)
            and all((c.isalpha() and c.lower() != c.upper()) or c in ".'-" for c in term))


# How the same name can be printed apart from how it is written in a rule (seen in the review of
# the over-redaction change, made-up names only): a soft hyphen inside it (`Jor\u00addan`, which
# a base-14 font prints and a text search reads as `Jor-dan`), a name broken with a hyphen over
# two lines that are two text blocks (the search joins a block's lines only), a ligature (`ﬁ` for
# `fi`), a mark that prints nothing (a zero-width space or joiner, a word joiner, a byte order
# mark), a compatibility form (a full-width letter, a decomposed accent), a dash that is not `-`,
# and a letter case a search does not fold (`ß` for `SS`). `fold` reads each of these alike, and
# `_Folded` finds a rule's text in a page read that way, each place on the glyphs it came from.
_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2212\ufe63\uff0d"), "-")
# an apostrophe and a quotation mark as a keyboard types them (`O’Brien` for `O'Brien`)
_QUOTES = {**dict.fromkeys(map(ord, "\u2018\u2019\u201a\u201b\u02bc\u2032\uff07"), "'"),
           **dict.fromkeys(map(ord, "\u201c\u201d\u201e\u201f\u2033\uff02"), '"')}
_MARKS = {**_DASHES, **_QUOTES}
LINE_END_HYPHENS = "-\u00ad\u2010\u2011\u2012\u2013"   # a line ending in one runs on into the next
_HYPHENS = set(LINE_END_HYPHENS) | {chr(k) for k in _DASHES}


def _ignorable(c: str) -> bool:
    """A format character: printed as nothing (a soft hyphen, a zero-width space, a joiner)."""
    return unicodedata.category(c) == "Cf"


def _fold_char(c: str) -> str:
    if _ignorable(c):
        return ""
    if c.isspace():
        return " "
    folded = unicodedata.normalize("NFKD", unicodedata.normalize("NFKD", c).casefold()).translate(_MARKS)
    return re.sub(r"\s", " ", folded)


def fold(text: str) -> str:
    """`text` as the loose search reads it: a compatibility form as its plain letters (NFKD: `ﬁ`
    as `fi`, `Ｊ` as `J`, an accent apart from its letter), what prints nothing dropped, any dash
    as `-`, any apostrophe as `'` and quotation mark as `"`, any letter case alike (`casefold`) and any run of white space as one space."""
    return re.sub(r" {2,}", " ", "".join(_fold_char(c) for c in text))


def _visible(text: str) -> str:
    return "".join(c for c in text if not _ignorable(c))


@functools.lru_cache(maxsize=4096)
def _loose(term: str, number: bool = False) -> re.Pattern | None:
    """A literal's search in folded text (`fold`): its characters in order, a hyphen optional
    between two of them (a soft hyphen a font prints as `-`, a name broken over two lines) but
    between two digits or in a short number, and a space optional. None for a literal that
    folds to nothing. A space in it is any one white space or none, a line's end too."""
    key = fold(term).strip()
    parts = []
    for i, c in enumerate(key):
        if c in " -":
            parts.append(r"\s?" if c == " " else "-?")
            continue
        if i and key[i - 1] not in " -" and not number and not (c.isdigit() and key[i - 1].isdigit()):
            parts.append("-?")
        parts.append(re.escape(c))
    search = re.compile("".join(parts))
    return None if search.fullmatch("") else search


def _broken(chars: list) -> bool:
    """A line that ends in a word broken off: a letter, then a hyphen (or a soft hyphen, an en
    dash), a mark that prints nothing or a space after it aside."""
    printed = "".join(c["c"] for c, _ in chars)
    printed = printed.rstrip("".join(set(c for c in printed if c.isspace() or (_ignorable(c) and c != "\u00ad"))))
    return printed[-1:] in tuple(LINE_END_HYPHENS) and _visible(printed[:-1])[-1:].isalpha()


def _starts_word(chars: list) -> bool:
    return fold("".join(c["c"] for c, _ in chars)).lstrip()[:1].isalpha()


_ELSEWHERE = -1          # a folded character read from another page (`_Folded`): never placed here

# How far below a broken line its word's end may be printed, in that line's heights; and how far
# to the side it may start (a column's lines start level, give or take an indent).
JOIN_DOWN = 1.5
JOIN_ACROSS = 2.0


def _continues(boxes: list, broken: list, starts: list) -> dict:
    """For each line that ends in a word broken off (`_broken`), the line its word ends on: the
    nearest below it in its column that starts with a letter, at most `JOIN_DOWN` of its heights
    down, whatever their order in the file; a line ends one word only."""
    out, taken = {}, set()
    for i in sorted((i for i, b in enumerate(broken) if b), key=lambda i: boxes[i][1]):
        x0, y0, x1, y1 = boxes[i]
        tall = max(y1 - y0, 1.0)
        best = None
        for j, (a0, b0, a1, b1) in enumerate(boxes):
            if j == i or j in taken or not starts[j] or b0 < y0 + 0.5 * tall or b0 - y1 > JOIN_DOWN * tall:
                continue
            if not (a0 < x1 and x0 < a1) and abs(a0 - x0) > JOIN_ACROSS * tall:
                continue                         # another column
            if best is None or (b0 - y1, abs(a0 - x0)) < best[0]:
                best = ((b0 - y1, abs(a0 - x0)), j)
        if best is not None:
            out[i] = best[1]
            taken.add(best[1])
    return out


def _page_lines(page) -> list:
    # plain tuples: a `Rect` made for each line and each place is what made this slow
    return [(tuple(line["bbox"]), [(c, n) for n, span in enumerate(line["spans"]) for c in span["chars"]])
            for block in page.get_text("rawdict")["blocks"] for line in block.get("lines", ())]


def _over_pages(doc, lines_of=None) -> list:
    """For each page, the words broken over its start and its end (`_Folded`'s `head` and
    `tail`): a page's lowest line that ends in a broken word no line of its own ends, and the
    next page's highest line in that column that starts with a letter; then the last page's lines
    and the next page's (`_Text.completed`), None where there is none."""
    lines = [lines_of(page) if lines_of else _page_lines(page) for page in doc]
    out = [[None, None] for _ in lines]
    for n in range(len(lines) - 1):
        here, there = lines[n], lines[n + 1]
        boxes = [b for b, _ in here]
        broken = [_broken(chars) for _, chars in here]
        done = _continues(boxes, broken, [_starts_word(chars) for _, chars in here])
        ends = [i for i, b in enumerate(broken) if b and i not in done]
        if not ends:
            continue
        i = max(ends, key=lambda i: boxes[i][3])
        x0, y0, x1, y1 = boxes[i]
        tall = max(y1 - y0, 1.0)
        column = [j for j, (b, chars) in enumerate(there) if _starts_word(chars)
                  and ((b[0] < x1 and x0 < b[2]) or abs(b[0] - x0) <= JOIN_ACROSS * tall)]
        if column:
            j = min(column, key=lambda j: there[j][0][1])
            out[n][1] = (i, there[j][1])
            out[n + 1][0] = (j, here[i][1])
    return [(*x, lines[n - 1] if n else None, lines[n + 1] if n + 1 < len(lines) else None) for n, x in enumerate(out)]


# A rule's text broken with a hyphen however the lines are laid out (seen in the reviews of the
# joins: lines far apart, a column's foot and the next column's head, a page's foot and the next
# page's after its running header, a neighbour on the same baseline, a caption between, a name in
# three pieces or split twice, lines out of reading order, a number broken at its own hyphen): the
# literal read as pieces, in order (`_chains`). The first starts a word anywhere; each other
# starts a line, or a run of text of its own within one (a neighbour MuPDF reads into the same
# line), on the same page or a later one of the two. A piece ends where the literal goes on: in
# a word, at a hyphen printed there (never between two digits); at the literal's own hyphen or a
# space, at its line's end. The last ends the literal, with no letter, digit or hyphen after it.
# One hyphen at least, and only pieces of one exact reading of the literal are hidden; a common
# word is hidden only where it starts a line. Not a short word or a short number (`word_bound`,
# `numeric`).
def _fold_line(chars) -> tuple[str, list, set]:
    """A line's characters, each (the character, its box, the run of text it is in), folded
    (`fold`) but a hyphen of any kind (a soft one too) kept as `-`: the text, each folded
    character's box, and where in the text a run other than the line's first starts."""
    t, o, runs, last = [], [], set(), None
    for ch, box, run in chars:
        if last is not None and run != last:
            runs.add(len(t))
        last = run
        for f in "-" if ch in LINE_END_HYPHENS else _fold_char(ch):
            if f == " " and (not t or t[-1] == " "):
                continue
            t.append(f)
            o.append(box)
    return "".join(t), o, runs


def _completable(term: str) -> bool:
    return not (numeric(term) or word_bound(term))


def _piece_starts(t: str, runs: set) -> list:
    """Where a piece other than the first may start in a folded line: its first character, or a
    run's (`_fold_line`), past spaces, with no letter or digit before it."""
    out = set()
    for r in [0, *runs]:
        while r < len(t) and t[r] == " ":
            r += 1
        if r < len(t) and (r == 0 or not t[r - 1].isalnum()):
            out.add(r)
    return sorted(out)


def _hyphened(texts: list) -> set:
    """The words a hyphen follows in folded lines."""
    return {re.split(r"[^0-9a-z\u00c0-\uffff]", t[:h])[-1] for t in texts
            for h in range(1, len(t)) if t[h] == "-" and t[h - 1].isalnum()}


def _chains(term: str, pages: list) -> set:
    """`term` read as pieces (see above) in `pages`, consecutive pages' folded lines, each
    (texts, runs): every piece of every exact reading whose first piece is on the first page, as
    (page, line, start, end), the end past a hyphen printed after it."""
    key = fold(term).strip()
    if not _completable(term) or len(key) < 2 or not any(w and w in key for texts, _ in pages
                                                         for w in _hyphened(texts)):
        return set()
    firsts = [[[s for s in range(len(t)) if t[s] == key[0] and (s == 0 or not t[s - 1].isalnum())]
               for t in texts] for texts, _ in pages]
    others = [[_piece_starts(t, r) for t, r in zip(texts, runs)] for texts, runs in pages]

    @functools.lru_cache(maxsize=None)
    def good(a: int, first: int, hyphen: bool):
        out, ok = set(), False
        for p in range(first, len(pages)) if a else [0]:
            for i, t in enumerate(pages[p][0]):
                for s in (firsts if a == 0 else others)[p][i]:
                    m = 0
                    while a + m < len(key) and s + m < len(t) and t[s + m] == key[a + m]:
                        m += 1
                    for b in range(a + 1, a + m + 1):
                        e = s + b - a
                        if b == len(key):
                            if a and hyphen and (e == len(t) or not (t[e].isalnum() or t[e] == "-")):
                                ok = True
                                out.add((p, i, s, e))
                            continue
                        before, after = key[b - 1], key[b]
                        if (before.isalnum() and after.isalnum() and not (before.isdigit() and after.isdigit())
                                and t[e:e + 1] == "-"):
                            then, end = (b, p, True), e + 1
                        elif after == "-" and before.isalnum() and t[e:e + 1] == "-" and not t[e + 1:].strip():
                            then, end = (b + 1, p, True), e + 1
                        elif after == " " and not t[e:].strip():
                            then, end = (b + 1, p, hyphen), e
                        else:
                            continue
                        rest = good(*then)
                        if rest is not None:
                            ok = True
                            out |= rest | {(p, i, s, end)}
        return frozenset(out) if ok else None
    return set(good(0, 0, False) or ())


class _Folded:
    """A page's characters (`_Text.lines`) folded (`fold`), a line at a time, each line ending in a
    line break (`\\n`) as the page's own text has it, so a pattern reaches no further than it
    does there; but a line that ends in a word broken off (`_broken`) runs on into the line its word
    ends on (`_continues`, by where the lines are printed, not their order in the file), its hyphen
    dropped. Over a page's end (`_over_pages`): `head`, (this page's line, the last page's line
    whose word it ends); `tail`, (this page's line, the next page's line its word ends on). The
    other page's characters are read, never placed here. Each folded character knows its glyph."""

    def __init__(self, lines: list, head: tuple | None = None, tail: tuple | None = None):
        self.glyphs: list = []           # (the line's number, the glyph's box)
        self.line_glyphs: list = []      # each line's first and last glyph
        parts = []
        for n, (_, chars) in enumerate(lines):
            first = len(self.glyphs)
            t, o = [], []
            for c, _ in chars:
                self.glyphs.append((n, c["bbox"]))
                for f in _fold_char(c["c"]):
                    if f == " " and (not t or t[-1] == " "):
                        continue
                    t.append(f)
                    o.append(len(self.glyphs) - 1)
            while t and t[-1] == " ":
                t.pop()
                o.pop()
            parts.append((t, o))
            self.line_glyphs.append((first, len(self.glyphs) - 1))
        boxes = [box for box, _ in lines]
        broken = [_broken(chars) for _, chars in lines]
        starts = [_starts_word(chars) for _, chars in lines]
        after = _continues(boxes, broken, starts)
        if tail is not None and tail[0] not in after:
            after[tail[0]] = "tail"
        top = head[0] if head is not None else None
        led = top is not None and top not in after.values()
        text: list[str] = []
        owner: list = []

        def unhyphen(t, o):
            return (t[:-1], o[:-1]) if t and t[-1] == "-" else (t, o)

        def chain(n):
            while True:
                t, o = parts[n]
                nxt = after.get(n)
                if nxt is not None:
                    t, o = unhyphen(t, o)
                text.extend(t)
                owner.extend(o)
                if nxt is None:
                    break
                if nxt == "tail":
                    read = list(fold("".join(c["c"] for c, _ in tail[1])).strip())
                    text.extend(read)
                    owner.extend([_ELSEWHERE] * len(read))
                    break
                n = nxt
            text.append("\n")
            owner.append(None)
        if led:
            read = list(fold("".join(c["c"] for c, _ in head[1])).strip())
            read, _ = unhyphen(read, read)
            text.extend(read)
            owner.extend([_ELSEWHERE] * len(read))
            chain(top)
        ends = set(v for v in after.values() if v != "tail") | ({top} if led else set())
        for n in range(len(lines)):
            if n not in ends:
                chain(n)
        self.text = "".join(text)
        self.owner = owner

    def boxes(self, start: int, end: int) -> list:
        """The folded text's `start:end` on this page, one box a line: on each line every glyph
        from its first to its last (a mark dropped between them too); on a line it runs on from,
        to that line's end (where the hyphen was dropped); on a line it runs on into, from that
        line's start. A part on another page (`head`, `tail`) has no box here."""
        own = self.owner[start:end]
        held = [o for o in own if o is not None and o >= 0]
        if not held:
            return []
        order = list(dict.fromkeys(self.glyphs[g][0] for g in held))
        span: dict[int, list] = {}
        for g in held:
            lo, hi = span.setdefault(self.glyphs[g][0], [g, g])
            span[self.glyphs[g][0]] = [min(lo, g), max(hi, g)]
        at = [k for k, o in enumerate(own) if o is not None and o >= 0]
        from_before = _ELSEWHERE in own[:at[0]]
        on_after = _ELSEWHERE in own[at[-1]:]
        out = []
        for k, n in enumerate(order):
            lo, hi = span[n]
            first, last = self.line_glyphs[n]
            if k < len(order) - 1 or on_after:
                hi = last
            if k > 0 or from_before:
                lo = first
            got = [self.glyphs[g][1] for g in range(lo, hi + 1)]
            out.append(pymupdf.Rect(min(b[0] for b in got), min(b[1] for b in got),
                                    max(b[2] for b in got), max(b[3] for b in got)))
        return out

    def places(self, search: re.Pattern) -> list:
        """Each match of `search`: (its boxes, the two folded characters before it, the match,
        the two after it)."""
        t = self.text
        out = []
        for m in search.finditer(t):
            boxes = self.boxes(m.start(), m.end()) if m.end() > m.start() else []
            if boxes:
                out.append((boxes, t[max(0, m.start() - 2):m.start()].rjust(2), m.group(0), t[m.end():m.end() + 2].ljust(2)))
        return out


# how far a box found one way may stand out of one found another way and still be the same place
_SAME = 0.75


class _Have:
    """The boxes already found on a page, looked up by the band of the page they are in, so that
    a page of thousands of places is not compared place by place (`_new`)."""

    def __init__(self, boxes=()):
        self.bands: dict[int, list] = {}
        for b in boxes:
            self.add(b)

    def add(self, b) -> None:
        for k in range(int(b[1] // 20), int(b[3] // 20) + 1):
            self.bands.setdefault(k, []).append(b)

    def holds(self, b) -> bool:
        """Whether one of them holds `b` whole: the same place, or a larger one around it."""
        return any(h[0] <= b[0] + _SAME and h[1] <= b[1] + _SAME and h[2] >= b[2] - _SAME and h[3] >= b[3] - _SAME
                   for h in self.bands.get(int(b[1] // 20), ()))


def _new(boxes: list, have) -> list:
    """The `boxes` no box of `have` (a list, or a `_Have`) holds whole: a place found in part
    another way is still covered whole."""
    have = have if isinstance(have, _Have) else _Have(have)
    out = []
    for b in boxes:
        if not have.holds(b):
            out.append(b)
            have.add(b)
    return out


def _compact(text: str) -> str:
    return re.sub(r"[\W_]", "", text).casefold()


def _forms(term: str) -> list[str]:
    """The ways a literal is searched for: as written; in upper, lower and title case when it has
    a letter beyond ASCII (a search matches the case of those only exactly: `JOSÉ` for `José`);
    and, of a number of nine digits (an SSN or a TIN), its digits run together or grouped as
    either is printed."""
    out = [term]
    if any(c.isalpha() and not c.isascii() for c in term):
        out += [term.upper(), term.lower(), term.title()]
    digits = re.sub(r"\D", "", term)
    if re.fullmatch(r"[\d\s-]+", term) and len(digits) == 9:
        out += [digits, f"{digits[:3]} {digits[3:5]} {digits[5:]}", f"{digits[:3]}-{digits[3:5]}-{digits[5:]}",
                f"{digits[:2]} {digits[2:]}", f"{digits[:2]}-{digits[2:]}"]
    return list(dict.fromkeys(out))


def digit_runs(words: list, term: str) -> list:
    """Where a nine-digit literal's digits are printed in groups along a row, a word or a box
    apiece (`123 | 45 | 6789`), a word of no letter or digit between them skipped: the groups'
    rectangles, joined."""
    digits = re.sub(r"\D", "", term)
    if not (re.fullmatch(r"[\d\s-]+", term) and len(digits) == 9):
        return []
    rows: dict[int, list] = {}
    for w in words:
        if re.fullmatch(r"[\d-]+|[^\w]+", w[4]):
            rows.setdefault(round(w[3]), []).append(w)
    out = []
    for row in rows.values():
        row.sort(key=lambda w: w[0])
        for i in range(len(row)):
            got, j = "", i
            while j < len(row) and len(got) < 9 and (j == i or row[j][0] - row[j - 1][2] <= 2 * _BOX_GAP):
                got += re.sub(r"\D", "", row[j][4])
                j += 1
            if got == digits and j - i >= 2 and re.sub(r"\D", "", row[i][4]):
                out.append(pymupdf.Rect(row[i][0], min(w[1] for w in row[i:j]),
                                        row[j - 1][2], max(w[3] for w in row[i:j])))
    return out


class _Text:
    """A page read once for every rule: its text and words at once; its searchable text, its
    characters line by line (`rawdict`) and its captions when first needed."""

    def __init__(self, page, over: tuple = (None, None)):
        self.page = page
        # the words broken over its start and end, the last page's and the next page's lines
        # (`_over_pages`)
        self.over = tuple(over) + (None,) * (4 - len(over))
        # a ligature (`ﬁ`) read as its letters, as the search reads it
        self.plain = page.get_text("text", flags=_PLAIN)
        self.words = page.get_text("words", flags=_WORDS)
        self.found: dict = {}

    @functools.cached_property
    def _searched(self):
        # the flags `search_for` makes its own with, but a ligature (`ﬁ`) read as its letters
        return self.page.get_textpage(flags=pymupdf.TEXT_DEHYPHENATE | pymupdf.TEXT_PRESERVE_WHITESPACE
                                      | pymupdf.TEXT_MEDIABOX_CLIP)

    def search(self, value: str) -> list:
        """`page.search_for(value)`, the page made searchable once, each value searched once."""
        if value not in self.found:
            self.found[value] = self.page.search_for(value, textpage=self._searched)
        return list(self.found[value])

    def everywhere(self, term: str) -> list:
        """Every place `term` is found at (`_forms`, `one_to_a_box`, `digit_runs`, and the folded
        page's, `loose`)."""
        have = ([b for form in _forms(term) for b in self.search(form)]
                + one_to_a_box(self.page, term, self.words) + digit_runs(self.words, term))
        held = _Have(have)
        return have + _new(self.loose(term), held) + _new(self.completed(term), held)

    @functools.cached_property
    def _lines_folded(self) -> list:
        return [_fold_line((c["c"], c["bbox"], n) for c, n in chars) for _, chars in self.lines]

    def _page_folded(self, k: int) -> tuple:
        """The last page's (2) or the next page's (3) lines folded, (texts, runs)."""
        folded = [_fold_line((c["c"], None, n) for c, n in chars) for _, chars in self.over[k]]
        return [t for t, _, _ in folded] or [""], [r for _, _, r in folded] or [set()]

    @functools.cached_property
    def _windows(self) -> list:
        """The pairs of pages a reading may run over that hold a hyphen, each with this page's
        place in it: the last page and this one, this one and the next."""
        def hyphen(lines):
            return any(c["c"] in _HYPHENS for _, chars in lines or () for c, _ in chars)
        own = ([t for t, _, _ in self._lines_folded] or [""], [r for _, _, r in self._lines_folded] or [set()])
        here = hyphen(self.lines)
        out = []
        if self.over[2] and (here or hyphen(self.over[2])):
            out.append(([self._page_folded(2), own], 1))
        if here or hyphen(self.over[3]):
            out.append(([own] + ([self._page_folded(3)] if self.over[3] else []), 0))
        return out

    def completed(self, term: str) -> list:
        """A literal read as pieces (`_chains`) over this page and the last, or this page and the
        next: each piece's place on this page."""
        out = []
        for pages, me in self._windows:
            for p, i, s, e in sorted(_chains(term, pages)):
                if p == me:
                    got = self._lines_folded[i][1][s:e]
                    out.append(pymupdf.Rect(min(g[0] for g in got), min(g[1] for g in got),
                                            max(g[2] for g in got), max(g[3] for g in got)))
        return out

    @functools.cached_property
    def folded(self) -> _Folded:
        return _Folded(self.lines, *self.over[:2])

    def loose(self, term: str, number: bool | None = None) -> list:
        """`term`'s places in the folded page (`_Folded`), a box a line; with `number` given, a
        short number's (True) or a short word's (False) only where it stands on its own there."""
        search = _loose(term, bool(number))
        if search is None:
            return []
        return [b for boxes, before, inner, after in self.folded.places(search)
                if number is None or _stands({"before": before, "inner": inner, "after": after}, number)
                for b in boxes]

    @functools.cached_property
    def lines(self) -> list:
        return _page_lines(self.page)

    @functools.cached_property
    def captions(self) -> list:
        return [pymupdf.Rect(w[:4]) for w in self.words
                if any(t in CAPTIONS for t in re.findall(r"[a-z0-9]+", re.sub(r"'s\b", "", w[4].casefold())))]

    def edges(self, box, value: str = "") -> dict | None:
        """What is around the text `box` covers on its line: `before` and `after`, two characters
        each (spaces past the line's ends), `inner` (that text), and `cut_before` / `cut_after`,
        whether the character beside it is in another span. None when no line's characters in
        it read as `value` (or a part of it, a place broken over lines), so the place is kept. Of
        lines that overlap (a caption printed into the top of a value's box), the one most level
        with `box` first."""
        x0, y0, x1, y1 = box

        def level(line):
            return min(line[0][3], y1) - max(line[0][1], y0)
        want = _compact(value)
        meeting = (x for x in self.lines if x[0][0] < x1 and x0 < x[0][2] and x[0][1] < y1 and y0 < x[0][3])
        for _, chars in sorted(meeting, key=level, reverse=True):
            inside = [i for i, (c, _) in enumerate(chars)
                      if x0 <= (c["bbox"][0] + c["bbox"][2]) / 2 <= x1
                      and y0 - 1 <= (c["bbox"][1] + c["bbox"][3]) / 2 <= y1 + 1]
            if not inside:
                continue
            text = "".join(c["c"] for c, _ in chars)
            first, last = inside[0], inside[-1]
            read = _compact(text[first:last + 1])
            if read and (read in want or want in read):
                # what is beside it past any mark that prints nothing (a zero-width space)
                prev = next((i for i in range(first - 1, -1, -1) if not _ignorable(text[i])), None)
                nxt = next((i for i in range(last + 1, len(text)) if not _ignorable(text[i])), None)
                return {"before": _visible(text[:first])[-2:].rjust(2), "after": _visible(text[last + 1:])[:2].ljust(2),
                        "inner": text[first:last + 1], "read": read,
                        "cut_before": prev is not None and chars[prev][1] != chars[first][1],
                        "cut_after": nxt is not None and chars[nxt][1] != chars[last][1]}
        return None

    def in_context(self, box, near: list) -> bool:
        """An identifier caption on the place's line or just above it, or another string of the
        rules beside it on its line."""
        tall = max(box.height, 1.0)
        for cap in self.captions:
            across = max(cap.x0 - box.x1, box.x0 - cap.x1, 0)
            if across > CONTEXT_ACROSS:
                continue
            level = min(box.y1, cap.y1) - max(box.y0, cap.y0) >= 0.5 * min(tall, cap.height)
            if level or 0 <= box.y0 - cap.y1 + 0.5 * tall <= CONTEXT_DOWN * tall:
                return True
        return any(min(box.y1, b.y1) - max(box.y0, b.y0) >= 0.5 * tall
                   and max(b.x0 - box.x1, box.x0 - b.x1) <= _BESIDE * tall for b in near if b != box)


def _word_stands(before: str, inner: str, after: str, cut_before: bool = False, cut_after: bool = False) -> bool:
    """A short word's place is another word's part only where a letter runs on into a letter at
    its end, in the same span and with no change from lower to upper case there."""
    def joined(outer: str, edge: str, upper_inside: bool, cut: bool) -> bool:
        if cut or not (outer.isalpha() and edge.isalpha()):
            return False
        lower, upper = (outer, edge) if upper_inside else (edge, outer)
        return not (lower.islower() and upper.isupper())
    return not (joined(before[-1], inner[0], True, cut_before) or joined(after[0], inner[-1], False, cut_after))


def _number_stands(before: str, after: str) -> bool:
    """A short number's place: no letter or digit beside it, and not inside a longer number (a
    digit past a separator beside it, or a `$` before it)."""
    return not (before[-1].isalnum() or after[0].isalnum() or "$" in before
                or (before[-1] in NUMBER_SEPARATORS and before[-2].isdigit())
                or (after[0] in NUMBER_SEPARATORS and after[1].isdigit()))


def _stands(e: dict, number: bool) -> bool:
    if number:
        return _number_stands(e["before"], e["after"])
    return _word_stands(e["before"], e["inner"], e["after"], e.get("cut_before", False), e.get("cut_after", False))


def _plain_places(plain: str, term: str) -> list[dict]:
    """`term`'s places in a page's text, any letter case, any spacing: what is around each, as
    `_Text.edges` gives it (no spans in the text)."""
    plain = _visible(plain)                     # a mark that prints nothing is not beside it
    search = re.compile(r"\s+".join(re.escape(part) for part in _visible(term).split()), re.IGNORECASE)
    return [{"before": plain[max(0, m.start() - 2):m.start()].rjust(2), "after": plain[m.end():m.end() + 2].ljust(2),
             "inner": m.group(0)} for m in search.finditer(plain)]


def _hits(text: _Text, value: str) -> list[tuple[list, bool]]:
    """`value`'s places as a search finds them: each a list of its pieces (one a line, a place
    printed over two lines in two) with what `edges` reads at each, and whether the pieces read
    as the whole value. A piece is another line of the place before it only when it is printed
    below it."""
    want, hits, piece, got = _compact(value), [], [], ""
    for box in [b for form in _forms(value) for b in text.search(form)]:
        if piece and box.y0 < piece[-1][0].y1 - 0.5 * box.height:
            hits.append((piece, False))
            piece, got = [], ""
        sides = text.edges(box, value)
        piece.append((box, sides))
        got += sides["read"] if sides else want      # a piece not read ends its place
        if len(got) >= len(want):
            hits.append((piece, True))
            piece, got = [], ""
    return hits + ([(piece, False)] if piece else [])


def _places(text: _Text, value: str, number: bool) -> list:
    """A short word's or a short number's places on the page that stand on their own, every
    piece of each: its true start (before its first piece) and its true end (after its last) are
    looked at; a place read in part or not read is kept, so it is hidden. The page's text says
    how many times it stands on its own, read without the places' geometry; should the places
    read fewer (their edges misread), every place it is found at is kept."""
    hits = _hits(text, value)
    standing = [h for h, whole in hits if not whole or h[0][1] is None or h[-1][1] is None
                or _stands(dict(h[0][1], after=h[-1][1]["after"], inner=h[0][1]["inner"][:1] + h[-1][1]["inner"][-1:],
                                cut_after=h[-1][1]["cut_after"]), number)]
    alone = sum(_stands(e, number) for e in _plain_places(text.plain, value))
    return [box for h in ([h for h, _ in hits] if len(standing) < alone else standing) for box, _ in h]


def _literal_places(text: _Text, rules: Rules, only: list | None = None) -> list:
    """Each literal's places on the page, as (box, the literal); `only`: these literals."""
    out, pending = [], []
    for term in rules.literals if only is None else only:
        if not (word_bound(term) or numeric(term)):
            out += [(b, term) for b in text.everywhere(term)]
            continue
        number = numeric(term)
        have = _places(text, term, number)
        places = [(b, term) for b in have + _new(text.loose(term, number), have)]   # standing in the folded page too
        if not number:
            out += places
        elif term in rules.found:
            out += places                                    # a label read it beside its caption
        else:
            pending += places
    near = [b for b, _ in out + pending]
    return out + [(b, t) for b, t in pending if text.in_context(b, near)]


def find_terms(page, rules: Rules, over: tuple = (None, None)) -> list:
    """Locate literal text, plus regex matches in extracted text, as (box, the text it hides): a
    short word or number only where it stands on its own (see `CAPTIONS` above); `over`: the words
    broken over the page's start and end (`_over_pages`). No OCR."""
    text = _Text(page, over)
    boxes = _literal_places(text, rules)
    for match in rules.matches(text.plain):
        value = match.group(0)
        if not value.strip():
            raise ReviewRequired("a pattern produced an empty match")
        found = text.search(value)
        if not found:
            # Do not quietly accept a detected value we cannot locate.
            raise Unhidden("a pattern's match could not be found on the page")
        boxes += [(b, value) for b in found]
    # then as the folded page reads (`fold`): a match printed with another dash, or with a mark
    # that prints nothing inside it, that the page's own text does not give
    have = _Have(b for b, _ in boxes)
    for match in rules.matches(text.folded.text):
        boxes += [(b, match.group(0)) for b in _new(text.folded.boxes(match.start(), match.end()), have)]
    unique = {tuple(round(v, 4) for v in b): (b, t) for b, t in boxes}
    return list(unique.values())


# A printed amount: what a redaction must never take part of. `41,770.30`, `(1,200)`, `$5.00`, `12`.
_FIGURE = FIGURE


def protect_figures(page, boxes: list, values: list[str], cut_at: list | None = None,
                    took_at: list | None = None) -> tuple[list, int]:
    """`boxes` kept off a printed figure that is not part of a hidden value and is printed on the
    line above or below — an identifier printed under an amount (seen: a long address line
    running under a W-2's box 1) would otherwise take the amount's first digit, and the copy would
    read $1,770.30 for $41,770.30 — by trimming the box's height, never its width: the identifier
    is hidden whole. A figure printed on the identifier's own line (seen: a worksheet's SSN set
    over a year's last three digits) goes with it: cutting the box back there left the SSN's last
    four printed. Returns the boxes and how many were trimmed; `cut_at` and `took_at`, given, get
    the index of each box trimmed and of each that takes a figure, for the person to look at."""
    parts = {w.casefold() for v in values for w in v.split()}
    figures = [pymupdf.Rect(w[:4]) for w in page.get_text("words")
               if _FIGURE.match(w[4]) and w[4].casefold() not in parts]
    kept, cut = [], 0
    for at, box in enumerate(boxes):
        box = pymupdf.Rect(box)
        touched = took = False
        for fig in figures:
            if not box.intersects(fig):
                continue
            if fig.width < 10 and box.contains(fig):
                continue                       # a digit of the value itself, one to a box
            over = min(box.y1, fig.y1) - max(box.y0, fig.y0)
            if over >= 0.6 * min(box.height, fig.height):
                took = True                    # on its own line: the identifier wins
                continue
            touched = True
            # a glyph is drawn taller than the word's box reads: keep a margin off the figure
            margin = 0.3 * fig.height
            if fig.y0 < box.y0:
                box.y0 = max(box.y0, fig.y1 + margin)   # the figure is on the line above
            else:
                box.y1 = min(box.y1, fig.y0 - margin)   # or below
        cut += touched
        if touched and cut_at is not None:
            cut_at.append(at)
        if took and took_at is not None:
            took_at.append(at)
        if not box.is_empty and box.height > 0.5:
            kept.append(box)
    return kept, cut


def textless_pages(doc) -> list[int]:
    return [page.number + 1 for page in doc if not page.get_text("text").strip()]


def preflight(doc, *, allow_scan: bool = False) -> None:
    if not doc.is_pdf or doc.needs_pass or doc.is_encrypted:
        raise ReviewRequired("encrypted or not a PDF")
    if doc.is_repaired:
        raise ReviewRequired("a damaged PDF that needed repair")
    # a fillable form arrives flattened (`flatten`); one still here could not be
    if doc.is_form_pdf or any(page.first_widget is not None for page in doc):
        raise ReviewRequired("an interactive form that could not be flattened; print it to a plain PDF first")
    catalog = doc.pdf_catalog()
    if doc.xref_get_key(catalog, "AcroForm")[0] != "null":
        raise ReviewRequired("form data (AcroForm/XFA); print it to a plain PDF first")
    if doc.xref_get_key(catalog, "OCProperties")[0] != "null":
        raise ReviewRequired("optional layers, which can hide text from the redaction; print it to a plain PDF first")
    for page in doc:
        if not allow_scan and not page.get_text("text").strip():
            raise ReviewRequired(f"page {page.number + 1} has no text layer")
        if any(a.type[0] == pymupdf.PDF_ANNOT_REDACT for a in (page.annots() or ())):
            raise ReviewRequired("it already holds redaction marks that were never applied")


def is_form(src: Path) -> bool:
    """A PDF with form data: fillable fields, or a form dictionary with none (a program that
    made the PDF can leave one behind). Both go through `flatten`; an XFA form is refused there."""
    if Path(src).suffix.lower() != ".pdf":
        return False
    with pymupdf.open(src) as doc:
        return bool(doc.is_pdf and not doc.needs_pass and (
            doc.is_form_pdf or any(page.first_widget is not None for page in doc)
            or doc.xref_get_key(doc.pdf_catalog(), "AcroForm")[0] != "null"))


def flatten(src: Path, dest: Path) -> bool:
    """A fillable form's fields made part of its pages (what each field holds becomes text, which
    the rules then find) and its form dictionary taken off, saved as `dest`; whether it had a
    field to make part of a page. XFA form data is refused: what it shows is not the page's text."""
    with pymupdf.open(src) as doc:
        catalog = doc.pdf_catalog()
        form = doc.xref_get_key(catalog, "AcroForm")
        if form[0] == "xref" and doc.xref_get_key(int(form[1].split()[0]), "XFA")[0] != "null":
            raise ReviewRequired("an XFA form, which ytax-paperwork cannot read; print it to a plain PDF first")
        fields = any(page.first_widget is not None for page in doc)
        doc.bake(annots=False, widgets=True)
        doc.xref_set_key(catalog, "AcroForm", "null")      # an empty one is left by bake, or was there
        doc.save(dest, garbage=4, deflate=True)
        return fields


# marked content with its properties (`/Span <</ActualText (…)>> BDC`, or a named property list):
# what a tag's alternate text rides in, inside a page's contents
_MARKED = re.compile(rb"/([^\s/<>\[\]()]+)\s*(?:<<(?:[^<>]|<[^<]|>[^>])*>>|/[^\s/<>\[\]()]+)\s*BDC")


def untag(doc) -> bool:
    """The accessibility tags taken off: the structure tree (with its alternate texts), each
    page's link into it, and the properties of the marked content in its pages and their form
    objects (a tag's alternate text goes with them; the text it marks stays)."""
    catalog = doc.pdf_catalog()
    tagged = doc.xref_get_key(catalog, "StructTreeRoot")[0] != "null"
    if not tagged:
        return False
    for key in ("StructTreeRoot", "MarkInfo"):
        doc.xref_set_key(catalog, key, "null")
    streams = set()
    for page in doc:
        doc.xref_set_key(page.xref, "StructParents", "null")
        streams.update(page.get_contents())
    streams.update(x for x in range(1, doc.xref_length())
                   if doc.xref_is_stream(x) and doc.xref_get_key(x, "Subtype")[1] == "/Form")
    for x in streams:
        raw = doc.xref_stream(x) or b""
        plain = _MARKED.sub(rb"/\1 BMC", raw)
        if plain != raw:
            doc.update_stream(x, plain)
    return True


def _forms_of(term: str) -> list[bytes]:
    """A literal as a PDF string can hold it: single bytes or UTF-16, in lower case."""
    return [raw.lower() for raw in (term.encode("latin-1", "ignore"), term.encode("utf-16-be")) if raw]


def _searches(term: str) -> list[re.Pattern]:
    """A literal's `_forms_of` as searches of a PDF's strings (lower case; in UTF-16, a neighbour
    after its zero byte): a short number with no letter or digit beside it and not inside a longer
    number; a short word with no letter beside it; any other literal anywhere."""
    out = []
    for raw in _forms_of(term):
        z = rb"\x00" if raw.startswith(b"\x00") else b""
        if numeric(term):
            out.append(re.compile(rb"(?<!" + z + rb"[a-z0-9])(?<![0-9][-.,/])(?<!\$)" + re.escape(raw)
                                  + rb"(?!" + z + rb"[a-z0-9])(?![-.,/][0-9])"))
        elif word_bound(term):
            out.append(re.compile(rb"(?<!" + z + rb"[a-z])" + re.escape(raw) + rb"(?!" + z + rb"[a-z])"))
        else:
            out.append(re.compile(re.escape(raw)))
    return out


# a PDF string, `(...)` (one level of balanced brackets inside) or `<hex>`; never `<<`
_LITERAL = re.compile(rb"\((?:[^\\()]|\\.|\((?:[^\\()]|\\.)*\))*\)", re.S)
_HEX = re.compile(rb"<([0-9A-Fa-f\s]*)>")
_ESCAPE = re.compile(rb"\\([0-7]{1,3}|.)", re.S)
_ESCAPED = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"\n": b"", b"\r": b""}


def _unescape(match) -> bytes:
    got = match.group(1)
    if got[:1].isdigit():
        return bytes([int(got, 8) & 0xFF])
    return _ESCAPED.get(got, got)


def strings_of(chunk: bytes) -> bytes:
    """The strings a PDF object or content stream holds, decoded and joined, in lower case: where
    text can be, and nothing else. A number that places or sizes what is drawn (seen 2026-11-04:
    a 4-digit literal found as the decimals of `301.12347 TD` on 30 pages) is not text."""
    out = [_ESCAPE.sub(_unescape, m.group(0)[1:-1]) for m in _LITERAL.finditer(chunk)]
    for m in _HEX.finditer(chunk):
        digits = re.sub(rb"\s", b"", m.group(1))
        out.append(bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode()))
    return b"\x00".join(out).lower()


_REFS = re.compile(r"(\d+) 0 R")


def _page_objects(doc, sources: dict) -> list[set]:
    """For each page, the objects it uses: everything its page object reaches by reference (its
    resources, fonts, form objects, annotations), not up the page tree."""
    out = []
    for page in doc:
        seen, todo = set(), [page.xref]
        while todo:
            x = todo.pop()
            if x in seen or x not in sources:
                continue
            seen.add(x)
            # /Parent climbs the page tree (every page); /P and /Pg are a tag's parent and page
            text = re.sub(r"/(?:Parent|P|Pg)\s+\d+ 0 R", "", sources[x])
            todo += [int(n) for n in _REFS.findall(text)]
        out.append(seen)
    return out


def _tag_page(sources: dict, x: int, page_of: dict) -> int | None:
    """A tag's page: its own /Pg, or its parent tag's (/P), a few levels up."""
    for _ in range(12):
        text = sources.get(x, "")
        m = re.search(r"/Pg\s+(\d+) 0 R", text)
        if m and int(m.group(1)) in page_of:
            return page_of[int(m.group(1))]
        m = re.search(r"/P\s+(\d+) 0 R", text)
        if not m:
            return None
        x = int(m.group(1))
    return None


def _string_search(term: str) -> re.Pattern | None:
    """A literal's search in a PDF's strings as `fold` reads them (`found_in`): a short number
    never (its byte search judges where it stands); a short word with no letter or digit beside it."""
    search = None if numeric(term) else _loose(term)
    if search is not None and word_bound(term):
        search = re.compile(r"(?<![^\W_])" + search.pattern + r"(?![^\W_])")
    return search


def found_in(doc, rules: Rules) -> list[dict]:
    """Each literal still in a string of a saved PDF's objects or decoded page contents, where a
    page's text search does not see it (a tag's alternate text, a field's value, a form object's
    stream; `strings_of`): `{"text", "pages", "elsewhere"}`. `pages`: every page that holds or uses it (its
    contents, an object it reaches, or a tag that names it as its page), so taking those pages
    out takes it out; `elsewhere`: an object no page uses holds it too."""
    terms = [(t, _searches(t), _string_search(t)) for t in rules.literals]
    terms = [(t, f, s) for t, f, s in terms if f or s]
    if not terms:
        return []
    sources = {x: doc.xref_object(x, compressed=True) for x in range(1, doc.xref_length())}
    held = {x: strings_of(src.encode("latin-1", "ignore") + b"\n" + ((doc.xref_stream(x) or b"")
                          if doc.xref_is_stream(x) and doc.xref_get_key(x, "Subtype")[1] == "/Form" else b""))
            for x, src in sources.items()}
    contents = [strings_of(page.read_contents()) for page in doc]
    # each string as `fold` reads it too: a name with a soft hyphen or a ligature inside
    folded_held = {x: fold(c.decode("cp1252", "replace")) for x, c in held.items()}
    folded_contents = [fold(c.decode("cp1252", "replace")) for c in contents]
    uses = _page_objects(doc, sources)
    page_of = {page.xref: page.number for page in doc}
    out = []
    for term, forms, loose in terms:
        def holds(raw, folded):
            return any(f.search(raw) for f in forms) or bool(loose and loose.search(folded))
        holders = {x for x, c in held.items() if holds(c, folded_held[x])}
        pages = {n for n, c in enumerate(contents) if holds(c, folded_contents[n])}
        pages |= {n for n, used in enumerate(uses) if used & holders}
        loose = holders - set().union(*uses)
        tagged = {x: _tag_page(sources, x, page_of) for x in loose}
        pages |= {n for n in tagged.values() if n is not None}
        elsewhere = any(n is None for n in tagged.values())
        if pages or elsewhere:
            out.append({"text": term, "pages": sorted(n + 1 for n in pages), "elsewhere": elsewhere})
    return out


# a page's drawing instructions, token by token: a string, `(...)` or `<hex>`; a dictionary's
# brackets; a TJ array's; a name; an instruction (`Tj`, `BDC`)
_TOKEN = re.compile(rb"\((?:[^\\()]|\\.|\((?:[^\\()]|\\.)*\))*\)|<<|>>|<[0-9A-Fa-f\s]*>|\[|\]"
                    rb"|/[^\s/\[\]()<>{}%]*|[A-Za-z'\"*]+", re.S)
_SHOWS = {b"Tj", b"TJ", b"'", b'"'}
# a word broken over two lines as pdfium reads them: its hyphen and the line's end
_BROKEN_AT = re.compile(r"(?<=[^\W\d_])[-\u00ad\u2010\u2011\u2012\u2013][^\S\n]*\r?\n\s*")


def _decoded(raw: bytes) -> str:
    return raw[2:].decode("utf-16-be", "replace") if raw[:2] == b"\xfe\xff" else raw.decode("cp1252", "replace")


# a simple font's named encodings (`_font_codes`), and the faces a font with none is read in
_ENCODINGS = ("WinAnsiEncoding", "StandardEncoding", "MacRomanEncoding", "PDFDocEncoding")
_STANDARD_FONTS = re.compile(r"^/?(?:[A-Z]{6}\+)?(?:Helvetica|Arial|Times|Courier)", re.IGNORECASE)
_DIFFERENCE = re.compile(r"(\d+)|/([^\s/\[\]()<>{}%]*)")
UNREADABLE = "\ufffd"       # a code whose glyph names no character: never read as a letter


def _glyph(name: str) -> str:
    """The character a glyph's name names (the Adobe Glyph List, `uniXXXX`, `uXXXX`), or
    `UNREADABLE`."""
    from pdfminer.encodingdb import name2unicode
    try:
        return name2unicode(re.sub(r"#([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), name))
    except (KeyError, ValueError):
        return UNREADABLE


def _font_codes(page) -> dict:
    """The page's fonts (by their resource names), each a table of what each of its codes draws:
    a simple font's named encoding, or its base encoding (StandardEncoding when it names none)
    with its `/Differences` read through their glyph names; a standard face with no encoding in
    StandardEncoding. None for a font whose codes cannot be read so (a composite font, a font
    with no encoding of its own and no standard face: its program says what it draws)."""
    from pdfminer.encodingdb import EncodingDB
    doc, out = page.parent, {}
    for xref, _, kind, base, name, *_ in page.get_fonts(full=True):
        how, encoding = doc.xref_get_key(xref, "Encoding")
        table = None
        if kind == "Type0":
            pass
        elif how == "name" and encoding[1:] in _ENCODINGS:
            table = EncodingDB.encodings[encoding[1:]]
        elif how == "null" and _STANDARD_FONTS.match(base):
            table = EncodingDB.encodings["StandardEncoding"]
        elif how in ("dict", "xref"):
            named = doc.xref_get_key(xref, "Encoding/BaseEncoding")[1][1:]
            table = dict(EncodingDB.encodings[named if named in _ENCODINGS else "StandardEncoding"])
            code = 0
            for number, glyph in _DIFFERENCE.findall(doc.xref_get_key(xref, "Encoding/Differences")[1]):
                if number:
                    code = int(number)
                else:
                    table[code] = _glyph(glyph)
                    code += 1
        out[name.encode()] = table
    return out


def _drawn_text(page, marks: bool = False) -> str:
    """The text `page`'s drawing instructions show, read from them, not from what the page's
    reader makes of them (its ActualText, its character map): each string a text-showing
    instruction draws a line, a TJ array's pieces joined, each code read as its font's encoding
    and glyph names say (`_font_codes`; a code they name no character for as `UNREADABLE`), a
    font whose codes cannot be read so passed over. `marks`: every string outside what is drawn
    too (a marked part's ActualText or alternate text), as a PDF's text string."""
    codes = _font_codes(page)
    out, pending, piece, depth, name, font = [], [], [], 0, b"", b""
    for m in _TOKEN.finditer(page.read_contents()):
        token = m.group(0)
        if token == b"[":
            depth = 1                            # a TJ array (they do not nest)
        elif token == b"]":
            pending += [b"".join(piece)][:depth]
            piece, depth = [], 0
        elif token[:1] == b"(":
            (piece if depth else pending).append(_ESCAPE.sub(_unescape, token[1:-1]))
        elif token[:1] == b"<" and token != b"<<":
            digits = re.sub(rb"\s", b"", token[1:-1])
            (piece if depth else pending).append(bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode()))
        elif token[:1] == b"/":
            name = token[1:]
        elif token not in (b"<<", b">>"):
            if token == b"Tf":
                font = name
            table = codes.get(font)
            if token in _SHOWS:              # what it draws, in a font whose codes can be read
                out += ["".join(table.get(b, UNREADABLE) for b in raw) for raw in pending] if table else []
            elif marks:                      # any other string (marks)
                out += [_decoded(raw) for raw in pending]
            pending = []
    return "\n".join(out + ([_decoded(raw) for raw in pending] if marks else []))


def _pdfium_texts(path: Path) -> list[str]:
    """Each page's text as pdfium reads it: a reader of its own, apart from the one that placed
    the boxes."""
    import pypdfium2 as pdfium
    out = []
    with pdfium.PdfDocument(str(path)) as pdf:
        for page in pdf:
            textpage = page.get_textpage()
            out.append(textpage.get_text_range().replace("\r\n", "\n"))
            textpage.close()
            page.close()
    return out


def other_reading(path: Path, rules: Rules, marks: bool = False) -> list[dict]:
    """What the rules find in the PDF at `path` read another way than the page's text search:
    each page's text as pdfium reads it and as its drawing instructions show it (`_drawn_text`),
    each read as written and as `fold` reads it, a line at a time. A literal anywhere (a short word
    where no letter or digit is beside it; a short number is judged by where it is printed, so
    not here), its pieces broken with a hyphen on a page and the next too (`_chains`), and
    every pattern; a kept string aside. `marks`: the drawing instructions' other strings too
    (`_drawn_text`). Each `{"page", "rule"}`: the page and the literal or the pattern found there."""
    terms = [(term, search) for term in rules.literals if not numeric(term)
             for search in [_string_search(term)] if search is not None]
    with pymupdf.open(path) as doc:
        drawn = [_drawn_text(page, marks) for page in doc]
    readings = [_pdfium_texts(path), drawn]
    pieces = [[[_fold_line((c, None, 0) for c in line)[0] for line in text.split("\n")] for text in reading]
              for reading in readings]
    found = []
    for n in range(len(drawn)):
        rules_here = set()
        for reading, lines in zip(readings, pieces):
            text = reading[n]
            folded = "\n".join(fold(line).strip() for line in _BROKEN_AT.sub("", text).split("\n"))
            after = lines[n + 1] if n + 1 < len(lines) else []
            rules_here |= {term for term, search in terms
                           if search.search(folded) or _chains(term, [(lines[n], [set()] * len(lines[n])),
                                                                      (after, [set()] * len(after))])}
            for pattern in rules.patterns:
                for m in [*pattern.finditer(text), *pattern.finditer(folded)]:
                    if m.end() > m.start() and not rules.kept(m.group(0)):
                        rules_here.add(pattern.pattern)
        found += [{"page": n + 1, "rule": rule} for rule in sorted(rules_here)]
    return found


def _cover_left(path: Path, into: Path, still: list) -> Path:
    """A copy of the PDF at `path`, for checking only, with what the page reader names as left on
    each page (`still`) taken out at its own places (`_Text.everywhere`): another reading of it
    (`other_reading`) then finds only what is printed, or hidden, anywhere else."""
    with pymupdf.open(path) as doc:
        over = _over_pages(doc)
        for x in still:
            page = doc[x["page"] - 1]
            text = _Text(page, over[page.number])
            boxes = [b for left in x["left"] for b in text.everywhere(left["text"])]
            for box in boxes:
                page.add_redact_annot(box, cross_out=False)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                  text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        doc.save(into)
    return into


def left_in(doc, rules: Rules) -> bool:
    """Whether a literal is still in a string of a saved PDF's objects or decoded page contents,
    in single bytes or UTF-16, as text or hex (`found_in`)."""
    return bool(found_in(doc, rules))


PICTURE_MIN_PT = 4          # a picture thinner than this either way holds nothing OCR reads


def _picture_words(page, box) -> list:
    """The words OCR reads in `box` of `page` as a reader sees it, in page points; none when OCR
    is not installed."""
    from PIL import Image
    from .words import OcrUnavailable, Word, ocr_image
    if box.width < PICTURE_MIN_PT or box.height < PICTURE_MIN_PT:
        return []
    pix = page.get_pixmap(clip=box, dpi=SCAN_DPI, alpha=False)
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    try:
        words = ocr_image(image, box.width, box.height)
    except OcrUnavailable:
        return []
    def moved(b):
        return None if b is None else (b[0] + box.x0, b[1] + box.y0, b[2] + box.x0, b[3] + box.y0)
    return [Word(w.x0 + box.x0, w.top + box.y0, w.x1 + box.x0, w.bottom + box.y0, w.text, w.size,
                 w.line_no, moved(w.ink), w.piece) for w in words]


def _pictures(page) -> list:
    return [b for b in (pymupdf.Rect(i["bbox"]) & page.rect for i in page.get_image_info())
            if not b.is_empty]


def _one_colour(doc, page, box) -> bool:
    """Whether the picture drawn at `box` is a single colour: one the take-out blanked (MuPDF
    writes a 1-bit picture back blank, of its size, rather than taking it off the page), so
    nothing in it shows. False when it cannot be told."""
    try:
        # listing the page's pictures by their objects reads each one too, and can fail as well
        for info in page.get_image_info(xrefs=True):
            if info.get("xref") and (pymupdf.Rect(info["bbox"]) & box).get_area() > 0.9 * box.get_area():
                return len(set(pymupdf.Pixmap(doc, info["xref"]).samples)) <= 1
    except (ValueError, RuntimeError):
        return False
    return False


def picture_place(page, box, blank: bool) -> dict:
    """Where a picture is, for the person to find it on the page: its page, the part of the page
    (`top`/`middle`/`bottom`, `left`/`centre`/`right`, by its middle), inches from the page's top
    left, its size in inches, and whether it is blank."""
    r = page.rect
    mx, my = (box.x0 + box.x1) / 2 - r.x0, (box.y0 + box.y1) / 2 - r.y0
    return {"page": page.number + 1,
            "part": ("top", "middle", "bottom")[min(2, int(3 * my / r.height))] + " "
                    + ("left", "centre", "right")[min(2, int(3 * mx / r.width))],
            "from_left_in": round((box.x0 - r.x0) / 72, 1), "from_top_in": round((box.y0 - r.y0) / 72, 1),
            "width_in": round(box.width / 72, 1), "height_in": round(box.height / 72, 1), "blank": blank}


def picture_plan(page, rules: Rules) -> tuple[list, list, bool]:
    """For each picture on a text-layer page, what OCR makes of it: the places a rule matches
    (painted black, within the picture), and the pictures with no words of their own (taken out:
    a logo, a signature, a photo, or every picture when OCR is not installed). A word OCR reads
    where the text layer has one is the page's text, not the picture's. Returns
    `(paint, take_out, kept)`, `kept` true when a read picture stays for the person to look at."""
    text = [pymupdf.Rect(w[:4]) for w in page.get_text("words")]
    paint, take_out, kept = [], [], False
    for box in _pictures(page):
        words = _picture_words(page, box)
        own = [w for w in words if sum(c.isalnum() for c in w.text) >= 2 and not any(
            pymupdf.Point((w.x0 + w.x1) / 2, (w.top + w.bottom) / 2) in t for t in text)]
        if len(own) < 2:
            take_out.append(box)
            continue
        kept = True
        paint += [r for r in (pymupdf.Rect(b) & box for b in match_boxes(words, rules)) if not r.is_empty]
    return paint, take_out, kept


class Stopped(Exception):
    """The person stopped the run: raised from `on_file` or `on_part`, between two files or two
    pages. The copy being made is not written (its half-made file is taken away)."""


def _say(on_part, stage: str, done: int = 0, of: int = 0) -> None:
    """Where one file's redaction is: `on_part(stage, done, of)`, `done` pages of `of` (0 of 0
    for a stage that is one step)."""
    if on_part is not None:
        on_part(stage, done, of)


# the stages of one file, in order, as the page names them
STAGES = ("reading its pages", "finding what to hide", "hiding", "saving the copy", "checking the copy")


def _left_refused() -> frozenset:
    from .library import PATTERNS
    return frozenset({"A string of your own", "What a label found"}
                     | {p["name"] for p in PATTERNS if p["id"] in ("ssn", "ein", "nine-digits")})


# what left printed after redaction refuses the copy (`redact_pdf`): a string of the rules, and a
# number an SSN, an ITIN or an EIN is printed as (`library.PATTERNS`)
LEFT_REFUSED = _left_refused()


def _reviewed_rectangles(page, areas: dict):
    """From displayed page fractions to rectangles in the PDF's unrotated coordinates."""
    r = page.rect
    return [pymupdf.Rect(x0 * r.width, y0 * r.height, x1 * r.width, y1 * r.height)
            * page.derotation_matrix for x0, y0, x1, y1 in areas.get(page.number, ())]


def _review_location(page, box) -> str:
    visible = box * page.rotation_matrix
    return (f"page {page.number + 1} (left {visible.x0 / page.rect.width:.1%}, "
            f"top {visible.y0 / page.rect.height:.1%})")


def _trim_reviewed(page, boxes: list) -> list:
    """Keep the selected characters while shaving off neighboring glyphs that only touch the edge."""
    if not boxes:
        return boxes
    reading = page.get_text("rawdict", flags=pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
    glyphs = [pymupdf.Rect(c["bbox"]) for block in reading["blocks"] for line in block.get("lines", ())
              for span in line["spans"] for c in span["chars"] if c["c"].strip()]
    adjusted = []
    for box in boxes:
        inside, nearby = [], []
        for glyph in glyphs:
            if not box.intersects(glyph):
                continue
            center = (glyph.tl + glyph.br) / 2
            (inside if box.contains(center) else nearby).append((glyph, center))
        # A pure image area or a manual mark between characters keeps its pixel rectangle.
        if not inside:
            adjusted.append(box)
            continue
        mask = pymupdf.Rect(box)
        for glyph, center in nearby:
            if not mask.intersects(glyph):
                continue
            choices = []
            if center.x <= box.x0:
                choices.append(pymupdf.Rect(glyph.x1 + .02, mask.y0, mask.x1, mask.y1))
            if center.x >= box.x1:
                choices.append(pymupdf.Rect(mask.x0, mask.y0, glyph.x0 - .02, mask.y1))
            if center.y <= box.y0:
                choices.append(pymupdf.Rect(mask.x0, glyph.y1 + .02, mask.x1, mask.y1))
            if center.y >= box.y1:
                choices.append(pymupdf.Rect(mask.x0, mask.y0, mask.x1, glyph.y0 - .02))
            safe = [choice for choice in choices if not choice.is_empty
                    and all(choice.intersects(target) for target, _ in inside)]
            if not safe:
                raise Unhidden(f"A reviewed area overlaps nearby text on {_review_location(page, box)}. "
                               "Adjust the marked area in the preview.")
            mask = max(safe, key=lambda choice: choice.get_area())
        adjusted.append(mask)
    return adjusted


def _verify_reviewed(doc, areas: dict) -> None:
    for index in areas:
        page = doc[index]
        for box in _reviewed_rectangles(page, areas):
            if page.get_text(clip=box).strip():
                raise Unhidden(f"Text remains in a reviewed area on {_review_location(page, box)} after redaction.")
            visible = box * page.rotation_matrix
            # Inspect the interior of the fill away from antialiasing and raster rounding.
            dx, dy = visible.width / 4, visible.height / 4
            clip = visible + (dx, dy, -dx, -dy)
            pix = page.get_pixmap(clip=clip, colorspace=pymupdf.csGRAY, alpha=False)
            if not pix.samples or max(pix.samples) > 32:
                raise Unhidden(f"A reviewed area on {_review_location(page, box)} could not be verified after redaction.")


def redact_pdf(src: Path, dest: Path, rules: Rules, on_part=None, *, areas: dict | None = None,
               allow_empty: bool = False) -> dict:
    """`on_part(stage, done, of)`: called at each stage (`STAGES`) and each page within it."""
    temp = dest.with_name(dest.stem + ".pending.pdf")
    scratch = dest.with_name(dest.stem + ".checking.pending.pdf")     # `_cover_left`'s
    if dest.exists() or temp.exists():
        raise ReviewRequired("the output already exists")
    try:
        verified_areas = {}
        with pymupdf.open(src) as doc:
            preflight(doc, allow_scan=areas is not None)
            if areas and max(areas) >= len(doc):
                raise ReviewRequired("A reviewed page could not be located.")
            untagged = untag(doc)
            terms, pictures = [], []
            over = _over_pages(doc)
            for page in doc:
                _say(on_part, "finding what to hide", page.number, len(doc))
                terms.append(find_terms(page, rules, over[page.number]))
                pictures.append(picture_plan(page, rules) if areas is None or rules or rules.blackout_pictures
                                else ([], [], False))
            plans = [[b for b, _ in t] for t in terms]
            count = sum(len(boxes) for boxes in plans) + sum(len(p[0]) for p in pictures)
            count += sum(len(boxes) for boxes in (areas or {}).values())
            if count == 0 and not any(rules.occur_on(page, over[page.number]) for page in doc):
                if other_reading(src, rules, marks=True):
                    raise Unhidden("another reading of it finds what the rules hide, where its text search does "
                                   "not: it cannot be placed, so it is neither redacted nor copied over")
                if not allow_empty:
                    raise NothingMatched("no rule matched anything in it; add rules for its identifiers")
            values = rules.literals + [m.group(0) for page in doc for m in rules.matches(page.get_text("text"))]
            cut_pages, partly, taken = [], [], []
            for i, page in enumerate(doc):
                cut_at: list[int] = []
                took_at: list[int] = []
                plans[i], cut = protect_figures(page, plans[i], values, cut_at, took_at)
                paint, cut_too = protect_figures(page, pictures[i][0], values)
                pictures[i] = (paint,) + pictures[i][1:]
                if cut or cut_too:
                    cut_pages.append(page.number + 1)
                if cut_at:
                    partly.append({"page": page.number + 1,
                                   "texts": list(dict.fromkeys(terms[i][k][1] for k in cut_at))})
                if took_at:
                    taken.append({"page": page.number + 1,
                                  "texts": list(dict.fromkeys(terms[i][k][1] for k in took_at))})
            if areas:
                reviewed_plans = {page.number: _trim_reviewed(page, _reviewed_rectangles(page, areas))
                                  for page in doc if page.number in areas}
                for index, boxes in reviewed_plans.items():
                    page = doc[index]
                    display = [box * page.rotation_matrix for box in boxes]
                    verified_areas[index] = [(box.x0 / page.rect.width, box.y0 / page.rect.height,
                                              box.x1 / page.rect.width, box.y1 / page.rect.height) for box in display]
            else:
                reviewed_plans = {}
            if areas is not None:
                count = sum(len(boxes) for boxes in plans)
                count += sum(len(paint) + len(take_out) for paint, take_out, _ in pictures)
                count += sum(len(boxes) for boxes in reviewed_plans.values())
            for page, boxes, (paint, take_out, _) in zip(doc, plans, pictures):
                _say(on_part, "hiding", page.number, len(doc))
                # Remove annotations (including comments and their contents), not just hide them.
                for annot in list(page.annots() or ()):
                    page.delete_annot(annot)
                for box in boxes:
                    page.add_redact_annot(box, fill=(0, 0, 0), cross_out=False)
                if boxes:
                    page.apply_redactions(
                        images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                        graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                        text=pymupdf.PDF_REDACT_TEXT_REMOVE,
                    )
                # then the pictures: a match painted black in it, an unread picture taken out
                # whole (covered entirely, its picture is dropped); the text layer is left alone
                for box in paint:
                    page.add_redact_annot(box, fill=(0, 0, 0), cross_out=False)
                whole = rules.blackout_pictures and take_out
                for box in take_out if not whole else ():
                    page.add_redact_annot(box, fill=False, cross_out=False)
                if paint or (take_out and not whole):
                    page.apply_redactions(
                        images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                        graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                        text=pymupdf.PDF_REDACT_TEXT_NONE,
                    )
                if whole:
                    # each picture OCR reads no words in, its object taken off the page whole (a
                    # 1-bit picture is otherwise written back blank and still drawn) and its place
                    # covered black; a picture under or over one of them goes with it
                    for box in take_out:
                        page.add_redact_annot(box, fill=(0, 0, 0), cross_out=False)
                    page.apply_redactions(
                        images=pymupdf.PDF_REDACT_IMAGE_REMOVE,
                        graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                        text=pymupdf.PDF_REDACT_TEXT_NONE,
                    )
                reviewed = reviewed_plans.get(page.number, [])
                for box in reviewed:
                    page.add_redact_annot(box, fill=(0, 0, 0), cross_out=False)
                if reviewed:
                    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                                          graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                                          text=pymupdf.PDF_REDACT_TEXT_REMOVE)
            doc.set_toc([])  # Bookmark titles may contain identifiers.
            # Keep any existing OCR text; never reset tax fields (forms are refused in preflight).
            doc.scrub(hidden_text=False, reset_fields=False, redactions=False)
            # New file, full rewrite: never an incremental save over an original.
            _say(on_part, "saving the copy")
            doc.save(temp, garbage=4, clean=True, deflate=True)
        still, seen, pictures_left = [], set(), []
        with pymupdf.open(temp) as check:
            if verified_areas:
                _verify_reviewed(check, verified_areas)
            over = _over_pages(check)
            for page, (_, take_out, _) in zip(check, pictures):
                _say(on_part, "checking the copy", page.number, len(check))
                showing = rules.left_on(page, over[page.number])
                if showing:
                    # kept, and named for the person: the page, each string or match, its kind of rule
                    still.append({"page": page.number + 1, "left": showing})
                    seen.update(x["text"] for x in showing)
                left = _pictures(page)
                # a picture to take out that is still drawn: the copy is kept, and the picture
                # named by its place, blank (nothing in it shows) or not, for the person to look at
                for b in left:
                    if any((b & gone).get_area() > 0.9 * b.get_area() for gone in take_out):
                        pictures_left.append(picture_place(page, b, _one_colour(check, page, b)))
                if any(match_boxes(_picture_words(page, b), rules) for b in left):
                    raise Unhidden("a rule still matches in a picture after redaction")
            # a string of the rules, or an identifier's number, still printed: never written. What
            # another kind of pattern matches is named for the person to look at
            refused = sorted({x["page"] for x in still if any(left["rule"] in LEFT_REFUSED for left in x["left"])})
            if refused:
                raise Unhidden("what the rules hide is still printed in the copy, on page "
                               + ", ".join(str(n) for n in refused) + ": it could not be hidden")
            if check.embfile_count() or check.has_annots() or check.is_form_pdf:
                raise ReviewRequired("attachments, annotations or form data remain")
            # a string still printed on a named page is in the file's objects too; any other in
            # them keeps the copy, named with its pages (or as elsewhere in the file) to look at
            in_structure = found_in(check, Rules([t for t in rules.literals if t not in seen], [], keep=rules.keep))
            if check.get_xml_metadata():
                raise ReviewRequired("XML metadata remains")
            if any(check.metadata.get(k) for k in (
                    "title", "author", "subject", "keywords", "creator", "producer",
                    "creationDate", "modDate")):
                raise ReviewRequired("document metadata remains")
            pages = len(check)
        # read again another way (pdfium, and the page's drawing instructions): what the reader
        # that placed the boxes cannot see, it cannot name either. What it names as left is taken
        # out of a copy for checking first, at its own places only: the same text anywhere else
        # on the page still counts
        missed = other_reading(_cover_left(temp, scratch, still) if still else temp, rules)
        if missed:
            raise Unhidden("another reading of the copy still finds what the rules hide, on page "
                           + ", ".join(str(p) for p in sorted({x["page"] for x in missed})))
        if areas is not None and count == 0 and not allow_empty:
            raise NothingMatched("No redaction was applied.")
        temp.rename(dest)
        return {"kind": "pdf", "pages": pages, "redactions": count,
                "picture_pages": [i + 1 for i, p in enumerate(pictures) if p[2]],
                "pictures_taken_out_pages": [i + 1 for i, p in enumerate(pictures) if p[1]],
                "pictures_blacked_out": rules.blackout_pictures,
                "partly_hidden_pages": cut_pages, "partly_hidden": partly, "figures_taken": taken,
                "untagged": untagged,
                "still_matching": still, "pictures_left": pictures_left, "in_structure": in_structure}
    finally:
        # No failed candidate should be mistaken for a completed output.
        for left in (temp, scratch):
            if left.exists():
                left.unlink()


def _plainer(text: str) -> str:
    """`text` with its compatibility forms as plain letters (NFKC: `ﬁ` as `fi`, a decomposed accent
    as one letter), what prints nothing dropped, any dash as `-` and any apostrophe or quotation
    mark as typed; its letter case kept."""
    return _visible(unicodedata.normalize("NFKC", text)).translate(_MARKS)


def redact_text(text: str, rules: Rules) -> tuple[str, int]:
    """`text` with every literal (any case) and every pattern match replaced by `MARK`."""
    count = 0
    text = _plainer(text)
    for term in sorted(rules.literals, key=len, reverse=True):
        text, n = re.subn(re.escape(_plainer(term)), MARK, text, flags=re.IGNORECASE)
        count += n
    for pattern in rules.patterns:
        text, n = rules.sub(pattern, text)
        count += n
    return text, count


SCAN_DPI = 200


def scan_boxes(page, rules: Rules) -> list[tuple[float, float, float, float]]:
    """Where `rules` match on a page read by ytax-paperwork (`words.Page`), in points."""
    return match_boxes(page.words, rules)


# How far past an OCR'd match a painted box reaches, in the match's line heights: further across
# than up and down, since a word's ends come from sharing its line's width out by character count
# (seen 2026-10-24: letter edges left beside a painted name), while a line above or below may hold
# a figure the return needs.
PAD_ACROSS = 0.6
PAD_DOWN = 0.3


def match_boxes(words: list, rules: Rules) -> list[tuple[float, float, float, float]]:
    """Where `rules` match among OCR `words`: each line is joined with single spaces and
    searched twice, as written (a literal in any case and with any spacing, and every pattern)
    and folded (`fold`: each literal as `_loose` reads it, and every pattern again); every word a
    match touches is covered whole, where its ink is in the picture (`Word.ink`, before a tilted
    scan was levelled).

    Each run of text as OCR read it (`Word.piece`) is searched by itself as well: on a made-up Form
    W-2 a tall box beside an address put its street and its town on one line, "26 Anytown, Example
    NY Birch", and the street given to hide stayed readable (seen 2026-12-27)."""
    lines: dict[tuple, list] = {}
    for w in words:
        lines.setdefault(("line", w.line_no), []).append(w)
        if w.piece is not None:
            lines.setdefault(("piece", w.piece), []).append(w)
    written = [re.compile(r"\s*".join(re.escape(p) for p in term.split()), re.IGNORECASE)
               for term in rules.literals if term.strip()] + rules.patterns
    folded = [x for x in (_loose(term) for term in rules.literals if term.strip()) if x] + rules.patterns
    boxes = []
    for words in lines.values():
        words.sort(key=lambda w: w.x0)
        for read_as, searches in ((str, written), (fold, folded)):
            boxes += _matched_words(words, read_as, searches, rules)
    return list(dict.fromkeys(boxes))                 # a match found both ways, once


def _matched_words(words: list, read_as, searches: list, rules: Rules) -> list:
    """`match_boxes` for one line's `words`, each read as `read_as` gives it."""
    text, spans, boxes = "", [], []
    for w in words:
        if text:
            text += " "
        read = read_as(w.text)
        spans.append((len(text), len(text) + len(read), w))
        text += read
    for search in searches:
        for m in search.finditer(text):
            if m.end() == m.start():
                raise ReviewRequired("a pattern produced an empty match")
            if rules.kept(m.group(0)):
                continue                          # a string the person unticked
            hit = [w.ink or (w.x0, w.top, w.x1, w.bottom)
                   for a, b, w in spans if a < m.end() and b > m.start()]
            tall = max(b[3] - b[1] for b in hit)
            boxes.append((min(b[0] for b in hit) - tall * PAD_ACROSS, min(b[1] for b in hit) - tall * PAD_DOWN,
                          max(b[2] for b in hit) + tall * PAD_ACROSS, max(b[3] for b in hit) + tall * PAD_DOWN))
    return boxes


def _scan_images(src: Path) -> list:
    """Each page of a scan as `(image, width_pt, height_pt)`: a PDF's pages rendered at SCAN_DPI,
    an image file's frames as they are."""
    from PIL import Image, ImageSequence
    if src.suffix.lower() in IMAGE_SUFFIXES:
        with Image.open(src) as img:
            dpi = img.info.get("dpi", (200, 200))[0] or 200
            return [(f.convert("RGB"), f.width * 72 / dpi, f.height * 72 / dpi)
                    for f in ImageSequence.Iterator(img)]
    import pypdfium2 as pdfium
    out = []
    with pdfium.PdfDocument(str(src)) as doc:
        for page in doc:
            w_pt, h_pt = page.get_size()
            out.append((page.render(scale=SCAN_DPI / 72).to_pil().convert("RGB"), w_pt, h_pt))
            page.close()
    return out


def redact_scan(src: Path, dest: Path, rules: Rules, pages: list | None = None, on_part=None,
                *, areas: dict | None = None, allow_empty: bool = False) -> dict:
    """A scan or photo: a PDF of its pages as pictures, with every place a rule matches painted
    black in the picture itself. The places come from ytax-paperwork's reading of the page (OCR on a
    page without a text layer); the copy is read again the same way and refused if a rule still
    matches. Every page becomes a picture, so no text layer, form data or metadata is carried.
    `pages`: the scan as ytax-paperwork already read it, if it has; `on_part` as for `redact_pdf`."""
    from PIL import ImageDraw
    from .words import read_pages
    temp = dest.with_name(dest.stem + ".pending.pdf")
    if dest.exists() or temp.exists():
        raise ReviewRequired("the output already exists")
    try:
        if pages is None and (areas is None or rules):
            _say(on_part, "reading its pages")
            pages = read_pages(src)
        images = _scan_images(src)
        if pages is not None and len(images) != len(pages) or areas and max(areas) >= len(images):
            raise ReviewRequired("its pages could not be matched with their reading")
        plans = []
        for n, (_, width, height) in enumerate(images):
            _say(on_part, "finding what to hide", n, len(images))
            boxes = scan_boxes(pages[n], rules) if pages is not None else []
            boxes.extend((x0 * width, y0 * height, x1 * width, y1 * height)
                         for x0, y0, x1, y1 in (areas or {}).get(n, ()))
            plans.append(boxes)
        count = sum(len(b) for b in plans)
        if count == 0 and not allow_empty:
            raise NothingMatched("no rule matched anything in it; add rules for its identifiers")
        out = pymupdf.open()
        for n, ((image, w_pt, h_pt), boxes) in enumerate(zip(images, plans)):
            _say(on_part, "hiding", n, len(images))
            sx, sy = image.width / w_pt, image.height / h_pt
            draw = ImageDraw.Draw(image)
            for x0, y0, x1, y1 in boxes:
                draw.rectangle([x0 * sx, y0 * sy, x1 * sx, y1 * sy], fill=(0, 0, 0))
            buf = io.BytesIO()
            image.save(buf, format="JPEG", quality=85)
            page = out.new_page(width=w_pt, height=h_pt)
            page.insert_image(page.rect, stream=buf.getvalue())
        out.set_metadata({})
        _say(on_part, "saving the copy")
        out.save(temp, garbage=4, clean=True, deflate=True)
        out.close()
        _say(on_part, "checking the copy")
        if (areas is None or rules) and any(scan_boxes(page, rules) for page in read_pages(temp)):
            raise Unhidden("a rule still matches after redaction")
        if areas:
            with pymupdf.open(temp) as check:
                _verify_reviewed(check, areas)
        temp.rename(dest)
        return {"kind": "scan", "pages": len(images), "redactions": count,
                "picture_pages": list(range(1, len(images) + 1)), "partly_hidden_pages": []}
    finally:
        if temp.exists():
            temp.unlink()


# what a copy's name may hold beside letters and digits: never a path's separator, a drive's colon
# or a character Windows refuses in a name
NAME_MARKS = " .,_-()[]{}&+'!#@=~$%"
NAME_ORDERS_MAX = 4        # words: a literal of more is looked for in a file name in its own order only
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(10)), *(f"LPT{n}" for n in range(10))}


def _folded_with_places(text: str) -> tuple[str, list[int]]:
    """`text` as `fold` reads it, each folded character's place in `text`."""
    out, at = [], []
    for k, c in enumerate(text):
        for f in _fold_char(c):
            out.append(f)
            at.append(k)
    return "".join(out), at


def _mark_spans(text: str, spans: list) -> str:
    """`text` with each (start, end) of `spans` (merged where they meet) replaced by `MARK`."""
    merged: list = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    for a, b in reversed(merged):
        text = text[:a] + MARK + text[b:]
    return text


def safe_stem(stem: str, rules: Rules) -> str:
    """A file name's stem with every rule match replaced, found as `fold` reads both (any case,
    a ligature, an accent, a soft hyphen, a curly apostrophe), anything but a letter or a digit
    between a literal's letters or nothing (`Casey.Example`, `CaseyExample`), and a literal of
    words with letters in any order of its words (`Example, Casey`, up to `NAME_ORDERS_MAX`
    words); then made a name only: anything but a letter, a digit or one of
    `NAME_MARKS` as `_` (never a path's separator, whatever compatibility form it was written in),
    no dot or space at its ends, never empty and never a name Windows keeps for a device."""
    stem = _plainer(stem)
    folded, at = _folded_with_places(stem)
    spans = []
    for term in rules.literals:
        words = [w for w in re.split(r"[\W_]+", fold(term)) if w]
        orders = (set(itertools.permutations(words)) if len(words) <= NAME_ORDERS_MAX
                  and any(c.isalpha() for c in term) else [words])
        for order in orders:
            letters = "".join(order)
            if letters:
                search = re.compile(r"[\W_]*".join(re.escape(c) for c in letters))
                spans += [(at[m.start()], at[m.end() - 1] + 1) for m in search.finditer(folded)]
    stem = _mark_spans(stem, spans)
    for pattern in rules.patterns:
        stem = rules.sub(pattern, stem)[0]
        folded, at = _folded_with_places(stem)
        stem = _mark_spans(stem, [(at[m.start()], at[m.end() - 1] + 1) for m in pattern.finditer(folded)
                                  if m.end() > m.start() and not rules.kept(m.group(0))])
    stem = "".join(c if c.isalnum() or c in NAME_MARKS else "_" for c in stem).strip(" .") or "unnamed"
    if stem.split(".")[0].strip().upper() in WINDOWS_RESERVED:
        stem = "_" + stem
    return stem


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_report(folder: Path) -> dict:
    path = Path(folder) / REPORT_NAME
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"files": []}


def originals(folder: Path) -> list[Path]:
    """Every original, in subfolders too (a person may sort `originals/` into `1099/`, `K-1/` …)."""
    root = Path(folder) / ORIGINALS
    if not root.is_dir():
        return []
    return sorted((p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in SUFFIXES
                   and not any(part.startswith((".", "~$")) for part in p.relative_to(root).parts)),
                  key=lambda p: original_name(folder, p).lower())


def original_name(folder: Path, path: Path) -> str:
    """An original's place in `originals/`, `1099/bank.pdf`: the name the report uses."""
    return path.relative_to(Path(folder) / ORIGINALS).as_posix()


def _is_scan(src: Path, *, reviewed: bool = False) -> bool:
    if src.suffix.lower() in IMAGE_SUFFIXES:
        return True
    with pymupdf.open(src) as doc:
        if reviewed:
            preflight(doc, allow_scan=True)
            return len(textless_pages(doc)) == len(doc)
        return bool(textless_pages(doc))


def redact_folder(folder: Path, rules: Rules, on_file=None, on_part=None, only=None, *, reviewed=None) -> dict:
    """Redact every original into `redacted/`; write and return the private report.
    `on_file(done, of, name)` is called before each original, with its name in `originals/`;
    `on_part(stage, done, of)` within it, as for `redact_pdf`. `only`: the originals' names (as
    `original_name` gives them) to redact again, the others' copies and records left as they are."""
    folder = Path(folder)
    inbox = folder / REDACTED
    inbox.mkdir(parents=True, exist_ok=True)
    pymupdf.TOOLS.set_small_glyph_heights(True)
    # Library diagnostics may contain document details; suppress default messages.
    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    before = read_report(folder).get("files", [])
    ours = {f.get("output"): f.get("sha256") for f in before if f.get("output")}
    previous = {f.get("original"): f for f in before}
    taken: set[str] = set()
    report = []
    sources = list(originals(folder))
    others: list = []
    if only is not None:
        chosen = set(only)
        sources = [s for s in sources if original_name(folder, s) in chosen]
        names = {original_name(folder, s) for s in sources}
        others = [f for f in before if f.get("original") not in names]
        # the copies of the originals not chosen keep their names
        taken = {str(f.get("output")).lower() for f in others if f.get("output")}
    from .review import ReviewItemsOpen, fingerprint, regions, rules_fingerprint
    rules_sha256 = rules_fingerprint(rules) if reviewed is not None else None
    for done, src in enumerate(sources):
        if on_file is not None:
            on_file(done, len(sources), original_name(folder, src))
        record = {"original": original_name(folder, src)}
        mine, name, flat, scan = rules, None, None, False
        try:
            if reviewed is not None:
                earlier = previous.get(record["original"], {})
                if earlier.get("output") and earlier.get("sha256"):
                    old = inbox / earlier["output"]
                    if (old.resolve().is_relative_to(inbox.resolve()) and old.is_file()
                            and _digest(old) == earlier["sha256"]):
                        old.unlink()
                if not src.resolve().is_relative_to((folder / ORIGINALS).resolve()):
                    raise ReviewRequired("The original must be inside the originals folder.")
            record["original_sha256"] = _digest(src)
            options = {}
            if reviewed is not None:
                entry = reviewed.get(record["original"])
                options["areas"] = regions(entry, record["original_sha256"])
                options["allow_empty"] = entry.get("confirmed_empty") is True
                record["review_sha256"] = fingerprint(entry)
                record["rules_sha256"] = rules_sha256
            work = src
            if is_form(src):
                # its fields' values become page text first, where the rules can find them
                flat = folder / f".ytax-paperwork-flattened-{done}.pdf"
                if flatten(src, flat):
                    record["flattened"] = True
                work = flat
            scan = _is_scan(work, reviewed=reviewed is not None)
            pages = None
            naming = mine
            override = None
            if reviewed is not None and (rules.labels or options["areas"]):
                from .detection import read_document

                _say(on_part, "reading its pages")
                reading = read_document(work)[1]
                if scan and rules.labels:
                    # The scan writer expects the same geometry as its renderer.
                    from .words import read_pages
                    pages = read_pages(work)
                mine = rules.for_pages(pages if pages is not None else reading)
                naming = _reviewed_name_rules(mine, entry, options["areas"], reading)
                if naming is None or any(safe_stem(part, naming) != part
                                         for part in _copy_name_parts(folder, src, naming)):
                    override = f"document-{done + 1}"
                    naming = mine
            elif rules.labels:
                from .words import iter_pages, read_pages

                _say(on_part, "reading its pages")
                pages = read_pages(work) if scan else None
                mine = rules.for_pages(pages if scan else iter_pages(work))
                naming = mine
            naming_options = {"stem_override": override} if override is not None else {}
            name = _place(folder, src, naming, ".pdf", taken, ours, **naming_options)
            dest = inbox / name
            if scan:
                record.update(redact_scan(work, dest, mine, pages, on_part, **options))
            else:
                record.update(redact_pdf(work, dest, mine, on_part, **options))
            if reviewed is not None and _digest(src) != record["original_sha256"]:
                dest.unlink()
                raise ReviewRequired("The original changed while its copy was being made.")
            if reviewed is not None and record["redactions"] == 0:
                record.update(status="copied", reason="You confirmed that this document needs no redaction.")
            else:
                record["status"] = "written"
            record.update(output=name, sha256=_digest(dest))
        except Stopped:
            # this file's copy is not written; the run's records so far are kept, and this one
            # says so (a copy of it from an earlier run was replaced when this one began)
            record.update(status="not written", reason="stopped before its copy was finished")
            report.append(record)
            _write_report(folder, report + others, before)
            raise
        except NothingMatched as why:
            taken.discard(name.lower())        # named before redaction began; the copy over is named anew
            if reviewed is not None:
                record.update(status="not written", reason="Nothing was hidden. Add a rule, mark an area, "
                              "or confirm in the page preview that no redaction is needed.")
            elif scan:
                # what OCR reads can miss a name: a scan nothing matched in is never copied as it is
                record.update(status="not written", reason=f"{why}; a scan or a photo is read by OCR, which can "
                              "miss what a rule would hide, so it is not copied over as it is: look at it")
            else:
                record.update(_copy_over(folder, src, mine, str(why), taken, ours))
        except ReviewItemsOpen as why:
            record.update(status="not written", reason=str(why), review_pending=why.count)
        except (ReviewRequired, OcrDamaged) as why:
            record.update(status="not written", reason=str(why))
        except Exception as exc:
            # Never a traceback: it could carry the document's text or a rule's value.
            record.update(status="not written", reason=f"it could not be processed ({type(exc).__name__})")
        finally:
            if flat is not None and flat.exists():
                flat.unlink()
        report.append(record)
        # written after every file: a run stopped part-way still knows every copy it wrote, and
        # the last run's records stand for the originals it did not reach
        _write_report(folder, report + others, before)
    if others:                                 # in the originals' order, as a whole run lists them
        order = {original_name(folder, s): n for n, s in enumerate(originals(folder))}
        report.extend(others)
        report.sort(key=lambda f: order.get(f.get("original"), len(order)))
        return _write_report(folder, report, [])
    return _write_report(folder, report, [])


def _reviewed_name_rules(rules: Rules, entry: dict, areas: dict, pages: list) -> Rules | None:
    """Include reviewed text in filename rules, even when the review was loaded from disk."""
    from .detection import _lines, box_of

    hidden = [item["value"] for item in entry["items"] if item["action"] == "hide" and item.get("value")]
    for page_index, boxes in areas.items():
        if page_index >= len(pages):
            return None
        page = pages[page_index]
        for x0, y0, x1, y1 in boxes:
            words = []
            for word in page.words:
                left, top, right, bottom = box_of(word)
                if (x0 <= (left + right) / (2 * page.width) <= x1
                        and y0 <= (top + bottom) / (2 * page.height) <= y1):
                    words.append(word)
            if not words:
                return None
            hidden.append(" ".join(word.text for line in _lines(words) for word in line))
    folded = {fold(value).strip() for value in hidden}
    return Rules(rules.literals + hidden, rules.sources,
                 keep=[value for value in rules.keep if fold(value).strip() not in folded])


def _copy_name_parts(folder: Path, src: Path, rules: Rules) -> list[str]:
    return [safe_stem(part, rules) for part in (*src.relative_to(folder / ORIGINALS).parent.parts, src.stem)]


def _place(folder: Path, src: Path, rules: Rules, suffix: str, taken: set, ours: dict,
           *, stem_override: str | None = None) -> str:
    """The name in `redacted/` for an original's copy: its place and its name, every rule match
    in them hidden, made unique in this run; the last run's copy there is removed, a file the
    person put there never."""
    stem = stem_override
    if stem is None:
        stem = "/".join(_copy_name_parts(folder, src, rules))
    name, n = f"{stem}{suffix}", 2
    while name.lower() in taken:
        name, n = f"{stem}-{n}{suffix}", n + 1
    dest = folder / REDACTED / name
    if not dest.resolve().is_relative_to((folder / REDACTED).resolve()):
        raise ReviewRequired("its copy's name would put it outside redacted/")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        if ours.get(name) != _digest(dest):
            raise ReviewRequired(f"redacted/{name} is a file ytax-paperwork did not write; move it, then try again")
        dest.unlink()                 # this run's copy replaces the last run's
    taken.add(name.lower())
    return name


def _copy_over(folder: Path, src: Path, rules: Rules, reason: str, taken: set, ours: dict) -> dict:
    """An original ytax-paperwork did not redact, copied into `redacted/` as it is (its name's rule
    matches hidden), so the folder holds every document; `reason` says why it is unchanged."""
    try:
        name = _place(folder, src, rules, src.suffix.lower(), taken, ours)
        shutil.copyfile(src, folder / REDACTED / name)
    except ReviewRequired as why:
        return {"status": "not written", "reason": f"{reason}; {why}"}
    except OSError as why:
        return {"status": "not written", "reason": f"{reason}; it could not be copied ({why.strerror})"}
    return {"status": "copied", "reason": reason, "output": name, "sha256": _digest(folder / REDACTED / name)}


def _write_report(folder: Path, report: list, before: list) -> dict:
    done = {f["original"] for f in report}
    rest = [f for f in before if f.get("original") not in done and f.get("status") in ("written", "copied")]
    data = {"pymupdf_version": pymupdf.VersionBind, "files": report + rest}
    (Path(folder) / REPORT_NAME).write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data
