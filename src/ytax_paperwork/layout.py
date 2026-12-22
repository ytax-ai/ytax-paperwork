# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""A page's words -> Markdown that keeps the page's layout, for a program or an AI assistant to read.

Nothing here knows a tax form. The job is to keep each printed caption with the figure printed
for it, in the one shape the reader can tie together: the same table CELL (`caption<br>figure`)
or the same table ROW (`| caption | figure |`). The reader places each row of the Markdown a
whole look-below apart from the next, so a figure written in the row after its caption is out of
reach and is asked, never taken — the safe way to lose it. The unsafe way is a cell that stacks
two boxes: the reader looks up to three lines down inside a cell, so a blank box would reach the
NEXT box's figure. Every rule below that starts a new cell exists to prevent that.

1. Lines are split into SEGMENTS at gutters wider than `GUTTER` (the reader's own).
2. A segment joins the BLOCK above it when it starts on the next line down, overlaps the block's
   last segment across the page, and none of these says it is a new box:
   - it begins with a box number and a caption (`2 Federal income tax`, `Box 2`, `Line 2`), or
     is a bare box number at the caption column's left edge (its caption read apart from it);
   - it is text that does not carry on the caption above (a wrapped caption starts in lower case
     or with `(`, or follows a line that stops mid-phrase): another box's caption, never stacked
     over a figure where a blank box could reach it;
   - the block already ended in a figure, or in a caption with its figure printed beside it
     (what follows is the next box's caption, or the next box's figure in a column of figures);
   - it overlaps two blocks above (a heading over two columns), or another segment of its own
     line claims the same block.
3. Blocks whose first line is the same printed line form a ROW; its cells run left to right.

Each row is written as its own one-row table, so the file reads as tables in any Markdown viewer.
"""
from __future__ import annotations

import html
import re
import statistics
from dataclasses import dataclass, field

from .words import Page, Word

GUTTER = 12.0
VALUE_BAND = 34.0                # how far below its caption the reader looks for a printed figure
DECORATION_RATIO = 3.0           # a word this many times the page's usual size is a stamp

_BOX_HEADER = re.compile(r"^(?:(?:[Bb]ox|[Ll]ine)\s+)?\d{1,2}[a-z]?\s+[A-Z]")
_BARE_BOX = re.compile(r"^(?:box|line)\s+\d{1,2}[a-z]?$", re.IGNORECASE)
_NUMBER_ONLY = re.compile(r"^\d{1,2}[a-z]?$")
_MID_PHRASE = re.compile(r"(,|-|\b(and|or|of|the|to|for|on|in|from|with|a|an))$", re.IGNORECASE)
_CODE = re.compile(r"^[A-Z0-9]{1,2}$|^[A-Z]{2,4}$")
# a printed amount, whole dollars or with cents, signed, in parentheses or as a percentage
# (`1,250`, `-4,800`, `(4,800)`, `$1,250.00`, `12.5%`): shared by the redaction, which keeps its
# boxes off one, and Find more to hide, which never suggests one
FIGURE = re.compile(r"^\(?-?\$?(\d{1,3}(,\d{3})*(\.\d{1,2})?|\d+\.\d{2})\)?%?$")
_FIGURE_TOKEN = re.compile(r"^(\(?-?\$?-?[\d,]*\d(\.\d+)?\)?%?|\$|[☐☑☒✓✔✗xX]|\[[^\]]*\])$")


@dataclass
class Segment:
    words: list[Word]
    line: int                    # ordinal of the printed line on the page
    reach: float = 0.0           # how far right its box may run: the next segment's start, or the page edge
    has_figure: bool = False     # a caption whose figure is printed beside it, on its own line

    @property
    def x0(self) -> float:
        return self.words[0].x0

    @property
    def x1(self) -> float:
        return self.words[-1].x1

    @property
    def top(self) -> float:
        return min(w.top for w in self.words)

    @property
    def bottom(self) -> float:
        return max(w.bottom for w in self.words)

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    def is_figure(self) -> bool:
        """An amount, a check mark or a marker — or a box's CODE: a one- or two-character code
        and at most two words of its meaning (`1 (normal)`, `G`, `HSA [X]`)."""
        if all(_FIGURE_TOKEN.match(w.text) for w in self.words):
            return True
        return (len(self.words) <= 3 and bool(_CODE.match(self.words[0].text))
                and not self.starts_box())

    def starts_box(self) -> bool:
        return bool(_BOX_HEADER.match(self.text) or _BARE_BOX.match(self.text))

    def continues(self, above: "Segment") -> bool:
        """Whether this text line carries on the caption above it (a wrapped caption), rather than
        starting another box's: it starts in lower case or with `(`, or the line above stops
        mid-phrase."""
        first = self.text[:1]
        return first.islower() or first in "(&" or bool(_MID_PHRASE.search(above.text))


@dataclass
class Block:
    segments: list[Segment] = field(default_factory=list)

    @property
    def last(self) -> Segment:
        return self.segments[-1]

    @property
    def first_line(self) -> int:
        return self.segments[0].line

    @property
    def x0(self) -> float:
        return min(s.x0 for s in self.segments)


def _overlap(a: Segment, b: Segment) -> float:
    return min(a.x1, b.x1) - max(a.x0, b.x0)


def _lines(words: list[Word]) -> list[list[Word]]:
    by: dict[int, list[Word]] = {}
    for w in words:
        if w.text.strip():
            by.setdefault(w.line_no, []).append(w)
    return [sorted(ws, key=lambda w: w.x0) for _, ws in sorted(by.items())]


def _segments(line: list[Word], ordinal: int, width: float) -> list[Segment]:
    out: list[Segment] = []
    for w in line:
        # a word that starts before the one before it ends is another run of text printed over
        # it (a box's figure set into the end of its neighbour's text): a segment of its own
        gap = w.x0 - out[-1].words[-1].x1 if out else None
        if gap is not None and -1.0 <= gap <= GUTTER:
            out[-1].words.append(w)
        else:
            out.append(Segment([w], ordinal))
    for seg, after in zip(out, [*out[1:], None]):
        seg.reach = after.x0 - GUTTER / 2 if after is not None else width
        seg.has_figure = after is not None and after.is_figure() and not seg.is_figure()
    return out


def _bound_reach(lines: list[list[Segment]], line_h: float) -> None:
    """A caption's box also ends where the next column's caption starts on a nearby line: a name
    printed alone on its line in the left column reaches no further than the right column's box
    captions beside it, so it cannot take a figure printed in that column."""
    captions = [s for segs in lines for s in segs if not s.is_figure()]
    for s in captions:
        for t in captions:
            if t.x0 > s.x1 and abs(t.top - s.top) <= 3 * line_h:
                s.reach = min(s.reach, t.x0 - GUTTER / 2)


def _below(seg: Segment, last: Segment) -> bool:
    """Whether `seg` sits in `last`'s box, across the page: overlapping it, or — for a figure, which
    a form prints right-aligned under a short caption — starting anywhere within its reach (by
    where it STARTS, as the reader decides a column's members)."""
    if _overlap(seg, last) > 0:
        return True
    return seg.is_figure() and last.x0 <= seg.x0 <= last.reach


def _figure_above(near: list["Block"]) -> "Block | None":
    """The caption block a figure belongs under, if any: the nearest caption above whose box
    holds the figure (`_below`, with reach bounded by `_bound_reach`). One that already holds its
    figure takes no other: what lies below it is the next box's."""
    near = [b for b in near if not b.last.is_figure() and not b.last.has_figure]
    if not near:
        return None
    return max(near, key=lambda b: b.last.bottom)


def _box_number_alone(seg: Segment, block: "Block") -> bool:
    """A bare box number (`9`, `12b`) set at the left edge of the caption column above is the next
    box's number, its caption read apart from it — never a figure or a code for the box above."""
    return (len(seg.words) == 1 and bool(_NUMBER_ONLY.match(seg.text))
            and abs(seg.x0 - block.segments[0].x0) <= 3.0)


def _without_decoration(words: list[Word]) -> list[Word]:
    sizes = [w.size for w in words if w.size > 0]
    if not sizes:
        return words
    usual = statistics.median(sizes)
    return [w for w in words if w.size < DECORATION_RATIO * usual]


def blocks(page: Page) -> list[Block]:
    words = _without_decoration(page.words)
    heights = [w.bottom - w.top for w in words if w.bottom > w.top]
    line_h = statistics.median(heights) if heights else 10.0
    lines = [_segments(line, ordinal, page.width) for ordinal, line in enumerate(_lines(words))]
    _bound_reach(lines, line_h)
    out: list[Block] = []
    for ordinal, segs in enumerate(lines):
        above: dict[int, Block] = {}
        for seg in segs:
            # a block above, in the same box; a stray word of another column on a line between
            # them does not separate the two. With none, the segment starts a block of its own,
            # and a figure stays on its own line's row, beside whatever caption that line prints.
            # A figure may sit as far under its caption as the reader looks on a printed page.
            reach = VALUE_BAND if seg.is_figure() else 1.5 * line_h
            near = [b for b in out if b.last.line < ordinal and _below(seg, b.last)
                    and -line_h / 2 <= seg.top - b.last.bottom <= reach]
            if seg.is_figure():
                # a block that also stands over a caption to the figure's left on its own line is a
                # heading over the row (a statement's title), not the figure's box: the figure
                # stays on its row, beside that caption
                left = [t for t in segs if t.x1 <= seg.x0 and not t.is_figure()]
                target = _figure_above([b for b in near
                                        if not any(_overlap(t, b.last) > 0 for t in left)])
                if target is not None:
                    above[id(seg)] = target
                continue
            if not near:
                continue
            nearest = max(b.last.bottom for b in near)
            tier = [b for b in near if b.last.bottom >= nearest - line_h / 2]
            if len(tier) == 1:
                above[id(seg)] = tier[0]
        claimed: dict[int, int] = {}
        for b in above.values():
            claimed[id(b)] = claimed.get(id(b), 0) + 1
        for seg in segs:
            target = above.get(id(seg))
            if target is not None and (
                    claimed[id(target)] > 1 or seg.starts_box() or target.last.is_figure()
                    or target.last.has_figure
                    or (not seg.is_figure() and not seg.continues(target.last))
                    or _box_number_alone(seg, target)):
                target = None
            if target is None:
                target = Block()
                out.append(target)
            target.segments.append(seg)
    return out


def rows(page: Page) -> list[list[Block]]:
    by: dict[int, list[Block]] = {}
    for b in blocks(page):
        by.setdefault(b.first_line, []).append(b)
    return [sorted(bs, key=lambda b: b.x0) for _, bs in sorted(by.items())]


def _cell(text: str) -> str:
    # `|` would split the reader's row; `<`, `>` and `&` are entities the reader unescapes
    return html.escape(text.replace("|", "¦"), quote=False)


def page_markdown(page: Page, count: int, name: str) -> str:
    # Keep the original marker for readers that use it to recognize blank boxes.
    out = [f"<!-- page {page.index + 1} of {count} · {name} · {page.source} · ytax-paperwork -->", ""]
    for row in rows(page):
        cells = ["<br>".join(_cell(s.text) for s in b.segments) for b in row]
        out.append("| " + " | ".join(cells) + " |")
        out.append("|" + "---|" * len(cells))
        out.append("")
    return "\n".join(out)


def document_markdown(pages: list[Page], name: str) -> str:
    return "".join(markdown_parts(pages, len(pages), name))


def markdown_parts(pages, count: int, name: str):
    """`document_markdown` a page at a time, from `pages` read one by one (`count` of them)."""
    held = None
    for p in pages:
        if held is not None:
            yield held + "\n"
        held = page_markdown(p, count, name)
    yield (held or "").rstrip() + "\n"
