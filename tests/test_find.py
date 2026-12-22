# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Find on made-up word boxes: what is suggested under an identifier's caption, and where the
reading stops. Synthetic values only."""
from __future__ import annotations

import pytest

from ytax_paperwork.suggest import labelled, page_suggestions, suggest
from ytax_paperwork.words import Page

from test_layout import page


def found(p: Page) -> dict:
    return {s.value: s.kind for s in page_suggestions(p)}


def test_an_id_numbers_caption_names_its_kind():
    assert found(page((40, 100, "Recipient's TIN"), (40, 112, "XXX-XX-4321"))) == {"XXX-XX-4321": "ID number"}
    assert found(page((40, 100, "RECIPIENT'S telephone no."), (40, 112, "(555) 010-0199"))) == {
        "(555) 010-0199": "telephone"}


def test_running_text_under_a_caption_ends_the_reading():
    for text in ("the payer's records show more months", "See your copy of the form",
                 "A b c d e f g h i j k l"):
        assert found(page((40, 100, "RECIPIENT'S name"), (40, 112, text), (40, 124, "Jordan Sample"))) == {}, text
    # an e-mail address is a value, whatever its letter case
    assert "jordan@example.com" in found(page((40, 100, "RECIPIENT'S name"), (40, 112, "jordan@example.com")))


def test_what_is_no_value_is_not_suggested():
    for text in ("(synthetic)", "Jo"):
        assert found(page((40, 100, "RECIPIENT'S name"), (40, 112, text))) == {}, text


def test_a_leader_line_ends_the_reading():
    p = page((40, 100, "RECIPIENT'S name"), (40, 112, "Jordan Sample"), (40, 124, "Interest . . . . 321.09"),
             (40, 136, "Riley Sample"))
    assert found(p) == {"Jordan Sample": "name or address"}


def test_a_fill_in_line_ends_the_reading():
    p = page((40, 100, "RECIPIENT'S name"), (40, 112, "Jordan Sample"), (40, 124, "Riley Sample ........"),
             (40, 136, "Riley Sample"))
    assert found(p) == {"Jordan Sample": "name or address"}


def test_a_page_with_no_words_suggests_nothing():
    assert page_suggestions(Page(0, 612, 792, [], "OCR")) == []


def test_a_file_that_cannot_be_read_is_named_or_raised(tmp_path):
    (tmp_path / "broken.pdf").write_bytes(b"not a pdf at all")
    skipped = []
    assert suggest([tmp_path / "broken.pdf"], ocr="never", skipped=skipped) == [] and skipped == ["broken.pdf"]
    with pytest.raises(Exception):
        suggest([tmp_path / "broken.pdf"], ocr="never")


def test_a_date_of_birth_printed_one_part_to_a_box_over_its_caption_is_found():
    """2026-11-05: a return printed each date of birth as `MM DD YYYY`, one part to a box, over
    "Your Date of Birth (MM/DD/YYYY)" and "Spouse's Date of Birth" (made-up dates here)."""
    p = page((180, 90, "04"), (202, 90, "12"), (224, 90, "1980"),
             (176, 100, "Your Date of Birth (MM/DD/YYYY)"),
             (180, 115, "09"), (202, 115, "30"), (224, 115, "1982"),
             (176, 125, "Spouse’s Date of Birth"),
             (176, 142, "Daytime Telephone Number"))
    got = [(s.value, s.kind, s.whose) for s in page_suggestions(p)]
    assert got == [("04 12 1980", "date of birth", "yours"), ("09 30 1982", "date of birth", "")]


def test_a_date_of_birth_under_its_caption_or_after_its_colon_is_found():
    assert found(page((300, 100, "Your date of birth (mmddyyyy)"), (300, 114, "04121980"))) == {
        "04121980": "date of birth"}
    assert found(page((40, 100, "Date of birth: 4/12/1980"))) == {"4/12/1980": "date of birth"}
    assert found(page((40, 100, "DOB"), (90, 100, "04-12-80"))) == {"04-12-80": "date of birth"}


def test_a_date_of_birth_caption_takes_no_other_date_and_no_amount():
    assert found(page((40, 100, "Date of birth"), (40, 112, "13/40/1980"))) == {}
    assert found(page((40, 100, "Date of birth: 1,250.00"))) == {}
    assert found(page((40, 100, "Date of birth"), (40, 160, "04/12/1980"))) == {}        # too far
    # a date elsewhere is never suggested
    assert found(page((40, 100, "Date paid"), (40, 112, "04/12/2025"))) == {}


def test_a_date_of_birth_is_suggested_in_every_way_it_is_written():
    from ytax_paperwork.suggest import variants
    assert variants("04 12 1980", "date of birth") == [
        "04/12/1980", "04-12-1980", "4/12/1980", "4-12-1980", "4 12 1980", "04121980"]
    assert variants("4-12-80", "date of birth") == ["04/12/80", "04-12-80", "04 12 80", "4/12/80", "4 12 80"]
    assert variants("not a date", "date of birth") == []


def test_a_date_between_two_captions_is_the_one_on_the_side_the_page_prints_its_dates():
    """Captions over their dates, as the return's second layout: the first date sits nearer the
    spouse's caption, but the page prints its dates under their captions."""
    p = page((300, 100, "Your date of birth (mmddyyyy)"), (300, 110, "04121980"),
             (300, 121, "Spouse's date of birth (mmddyyyy)"), (300, 131, "09301982"))
    got = sorted((s.value, s.whose) for s in page_suggestions(p))
    assert got == [("04121980", "yours"), ("09301982", "")]


def test_a_date_on_the_other_side_of_the_pages_way_is_still_suggested():
    # one caption shows its dates under it; another's only date is over it: kept all the same
    p = page((40, 100, "Your date of birth"), (40, 110, "04121980"),
             (300, 300, "07 01 1975"), (296, 310, "Date of birth"))
    assert sorted(s.value for s in page_suggestions(p)) == ["04121980", "07 01 1975"]


def test_no_owner_word_and_a_merged_caption_keep_the_column_to_the_birth_caption():
    p = page((40, 90, "123456789"), (150, 90, "04"), (172, 90, "12"), (194, 90, "1980"),
             (40, 100, "Social Security Number Date of Birth"))
    assert [(s.value, s.kind) for s in page_suggestions(p) if s.kind == "date of birth"] == [
        ("04 12 1980", "date of birth")]


def test_a_whole_dollar_amount_is_never_suggested():
    """A return prints whole dollars (`1,250`, `-4,800`); under an identifier's caption
    they were suggested as ID numbers. An identifier's own shape still is."""
    for amount in ("1,250", "-4,800", "(4,800)", "$1,250", "$ 1,250.00", "-4800", "(4800)"):
        assert found(page((40, 100, "Recipient's TIN"), (40, 112, amount))) == {}, amount
        assert found(page((40, 100, f"Account number: {amount}"))) == {}, amount
    assert found(page((40, 100, "Recipient's TIN"), (40, 112, "12-3456789"))) == {"12-3456789": "ID number"}
    assert found(page((40, 100, "Recipient's TIN"), (40, 112, "123456789"))) == {"123456789": "ID number"}


def test_a_whole_dollar_amount_is_not_hidden_by_a_label_rule():
    from ytax_paperwork.library import label
    p = page((40, 100, "Recipient's TIN"), (40, 112, "1,250"), (200, 100, "RECIPIENT'S name"),
             (200, 112, "Jordan Sample"), (200, 124, "-4,800"))
    got = labelled([p], [label("ssn"), label("name")])
    assert "1,250" not in got and "-4,800" not in got and "Jordan Sample" in got


def _worksheet(top: str) -> Page:
    rows = [(40, 100, top), (300, 100, "EIN 12-3456789"),
            (40, 124, "Description"), (220, 124, "Current year"), (320, 124, "Prior year"), (420, 124, "Amount"),
            (40, 136, "Ordinary business income (loss)"), (220, 136, "1,250"), (320, 136, "-4,800"),
            (420, 136, "3,000"),
            (40, 148, "Net rental real estate income (loss)"), (220, 148, "700"), (420, 148, "700"),
            (40, 160, "Section 179 deduction"), (220, 160, "(2,000)")]
    return page(*rows)


def test_a_worksheets_headings_and_captions_are_never_names():
    """A K-1 summary's column headings and row captions, under `Entity Name`, were
    suggested as names. The table under a label ends its column."""
    for top in ("Entity Name  Made-up Fund LP", "Name of Entity"):
        got = found(_worksheet(top))
        assert set(got) == {"12-3456789"}, (top, got)
    # the entity's name printed under its caption is still found, and is the business's
    p = page((40, 100, "Name of Entity"), (40, 112, "Made-up Fund LP"), (40, 124, "Description"),
             (220, 124, "Amount"), (40, 136, "Ordinary business income (loss)"), (220, 136, "1,250"))
    assert [(s.value, s.whose) for s in page_suggestions(p)] == [("Made-up Fund LP", "the payer's")]


def test_a_worksheets_headings_are_not_hidden_by_a_label_rule():
    from ytax_paperwork.library import label
    got = labelled([_worksheet("Name")], [label("name")])
    assert not {"Description", "Amount", "Current year", "Prior year",
                "Ordinary business income (loss)"} & set(got), got


def test_a_name_made_of_table_words_and_others_is_still_a_name():
    got = found(page((40, 100, "RECIPIENT'S name"), (40, 112, "Jordan Sample"), (40, 124, "Real Estate Partners LLC")))
    assert got == {"Jordan Sample": "name or address", "Real Estate Partners LLC": "name or address"}


def test_identity_is_not_an_entity():
    from ytax_paperwork.suggest import _whose
    assert _whose("Identity Protection PIN") == "" and _whose("Name of Entity") == "the payer's"
