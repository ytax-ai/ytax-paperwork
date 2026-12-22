# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""The layout rules, on made-up word boxes: each case is a page shape a form or statement prints,
and what the Markdown must keep together — or keep apart."""
from __future__ import annotations

from ytax_paperwork.layout import document_markdown, rows
from ytax_paperwork.words import Page, group_lines


def page(*words: tuple[float, float, str], size: float = 7.0, width: float = 612.0) -> Page:
    """Words as (x0, top, text); each word's width is 5 points a character, its height `size`."""
    raw = []
    for x0, top, text in words:
        for part in text.split():
            raw.append(dict(x0=x0, x1=x0 + 5 * len(part), top=top, bottom=top + size,
                            text=part, size=size))
            x0 += 5 * len(part) + 3
    return Page(0, width, 792.0, group_lines(raw), "text layer")


def cells(p: Page) -> list[list[str]]:
    return [[" / ".join(s.text for s in b.segments) for b in row] for row in rows(p)]


def test_a_right_aligned_figure_stays_under_its_short_caption():
    p = page((320, 100, "1 Interest income"), (490, 112, "843.00"))
    assert cells(p) == [["1 Interest income / 843.00"]]


def test_a_blank_box_never_reaches_the_next_boxs_figure():
    # box 1 is blank; box 3's caption and figure sit right under it in the same column
    p = page((320, 100, "1 Wages, tips"), (320, 110, "3 Social security wages"), (430, 120, "500.00"))
    assert cells(p) == [["1 Wages, tips"], ["3 Social security wages / 500.00"]]


def test_a_figure_beside_its_caption_is_never_taken_by_the_caption_above():
    # a statement: line 1's figure is blank; line 2 prints its caption and figure side by side
    p = page((50, 100, "Early withdrawal penalty"), (50, 110, "Interest income"), (400, 110, "321.09"))
    assert cells(p) == [["Early withdrawal penalty"], ["Interest income", "321.09"]]


def test_a_left_column_name_does_not_take_a_right_column_figure():
    p = page((50, 100, "RECIPIENT'S name"), (320, 100, "4 Federal income tax withheld"),
             (50, 110, "Jordan Sample"), (490, 112, "1,126.00"))
    assert ["4 Federal income tax withheld / 1,126.00"] in [
        [c for c in row if c.startswith("4 ")] for row in cells(p)]


def test_a_column_of_figures_is_never_stacked_in_one_cell():
    p = page((50, 100, "Ordinary dividends"), (400, 100, "100.00"),
             (50, 110, "Qualified dividends"), (400, 110, "60.00"))
    assert cells(p) == [["Ordinary dividends", "100.00"], ["Qualified dividends", "60.00"]]


def test_a_caption_that_wraps_keeps_its_figure():
    p = page((320, 100, "1 Wages, tips, other"), (320, 109, "compensation"), (450, 119, "43,780.00"))
    assert cells(p) == [["1 Wages, tips, other / compensation / 43,780.00"]]


def test_a_heading_over_two_columns_starts_its_own_cell():
    p = page((50, 100, "Part III Shareholder's Share of Current Year Income"),
             (50, 110, "1 Ordinary business income"), (300, 110, "2 Net rental real estate"))
    assert cells(p)[1] == ["1 Ordinary business income", "2 Net rental real estate"]


def test_a_box_number_read_apart_from_its_caption_is_not_a_figure():
    # OCR set box 9's number on its own line under box 8's caption
    p = page((320, 100, "8 Tax-exempt interest"), (320, 110, "9"), (340, 120, "Specified private"))
    assert ["8 Tax-exempt interest"] in cells(p)
    assert all("8 Tax-exempt interest / 9" not in c for row in cells(p) for c in row)


def test_two_captions_without_box_numbers_never_share_a_cell():
    # a blank first box must not reach the second box's figure
    p = page((50, 100, "Total ordinary dividends"), (50, 110, "Qualified dividends"),
             (160, 120, "60.00"))
    assert cells(p) == [["Total ordinary dividends"], ["Qualified dividends / 60.00"]]


def test_a_stamp_is_left_out():
    p = page((50, 100, "1 Interest income"), (60, 112, "843.00"))
    p.words.append(type(p.words[0])(300, 50, 340, 90, "S", 40.0, 99))
    assert "S" not in document_markdown([p], "x.pdf").split()


def test_the_markdown_escapes_what_would_break_a_row():
    p = page((50, 100, "A | B <c> & d"))
    md = document_markdown([p], "x.pdf")
    assert "| A ¦ B &lt;c&gt; &amp; d |" in md
    assert md.startswith("<!-- page 1 of 1 · x.pdf · text layer · ytax-paperwork -->")


def test_words_with_no_size_and_blank_words_are_kept_as_they_are():
    from ytax_paperwork.layout import blocks
    from ytax_paperwork.words import Word
    p = page((50, 100, "Interest income"), (400, 100, "321.09"), size=0)
    assert cells(p) == [["Interest income", "321.09"]]
    p.words.append(Word(60, 140, 70, 147, " ", 7.0, 9))
    assert [b.segments[0].text for b in blocks(p)] == ["Interest income", "321.09"]


def test_a_caption_under_two_captions_alike_near_starts_its_own_cell():
    p = page((50, 100, "Payer name"), (130, 100, "Payer office"), (90, 110, "Branch office address"))
    assert ["Branch office address"] in cells(p)


def test_markdown_a_page_at_a_time_is_the_same_as_the_whole_document_at_once():
    from ytax_paperwork.layout import markdown_parts, page_markdown
    a = page((40, 100, "RECIPIENT'S name"), (40, 112, "Jordan Sample"))
    b = page((40, 100, "1 Interest income"), (40, 112, "321.09"))
    b.index = 1
    whole = "\n".join(page_markdown(p, 2, "x.pdf") for p in (a, b)).rstrip() + "\n"
    assert "".join(markdown_parts(iter([a, b]), 2, "x.pdf")) == whole == document_markdown([a, b], "x.pdf")
    assert "".join(markdown_parts(iter([]), 0, "x.pdf")) == "\n"


def test_a_rows_figure_stays_beside_its_caption_not_under_the_title_above():
    # a statement's title spans the page; the first row's figure, right-aligned within reach of
    # it, belongs to the caption printed on its own line
    p = page((50, 60, "2025 Statement of Interest Income and Other Amounts Paid To You"),
             (50, 90, "Tax-Exempt Interest"), (450, 90, "$45.00"),
             (50, 112, "Interest Income"), (450, 112, "$321.09"))
    assert cells(p) == [["2025 Statement of Interest Income and Other Amounts Paid To You"],
                        ["Tax-Exempt Interest", "$45.00"], ["Interest Income", "$321.09"]]


def test_a_figure_under_its_box_keeps_its_box_beside_other_text():
    # the form's grid: box 1's figure sits under its caption, beside the employer's name to the left
    p = page((50, 100, "c Employer's name"), (320, 100, "1 Wages, tips"),
             (50, 112, "Synthetic Employer Inc"), (400, 112, "500.00"))
    assert ["1 Wages, tips / 500.00"] in [r[1:] for r in cells(p)]
