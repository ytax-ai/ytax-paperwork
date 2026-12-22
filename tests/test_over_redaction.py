# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Only two shapes of literal are judged where they stand (seen 2026-12-02, counted only: a
3-letter string hidden inside 1,760 longer words, a 2-digit one in every amount and date); every
other literal and every pattern match is hidden wherever it is found. Every page here is made up."""
from __future__ import annotations

import pymupdf
import pytest

from ytax_paperwork import redact
from ytax_paperwork.library import LABELS, PATTERNS
from ytax_paperwork.redact import Rules, find_terms, redact_folder, redact_pdf

from test_redact import make_pdf, text_of

PATTERN = {p["id"]: p["regex"] for p in PATTERNS}


def _hidden(tmp_path, lines, rules):
    """The texts `find_terms` hides on a one-page PDF of `lines`, each as the page's words it covers."""
    make_pdf(tmp_path / "page.pdf", lines)
    with pymupdf.open(tmp_path / "page.pdf") as doc:
        page = doc[0]
        words = page.get_text("words")
        out = []
        for box, _ in find_terms(page, rules):
            out.append(" ".join(w[4] for w in words if pymupdf.Rect(w[:4]).intersects(box)
                                and (pymupdf.Rect(w[:4]) & box).get_area() > 0.3 * pymupdf.Rect(w[:4]).get_area()))
        return sorted(out)


def _copy(tmp_path, lines, rules, name="statement.pdf"):
    """The redacted copy's text and its report line, of a one-page PDF of `lines`."""
    (tmp_path / "originals").mkdir(exist_ok=True)
    make_pdf(tmp_path / "originals" / name, lines)
    [done] = redact_folder(tmp_path, rules)["files"]
    assert done["status"] == "written", done
    return text_of(tmp_path / "redacted" / done["output"]), done


def test_the_two_shapes_judged_where_they_stand():
    assert redact.word_bound("Lee") and redact.word_bound("Q.J.") and redact.word_bound("Ли")
    assert not redact.word_bound("Casey") and not redact.word_bound("李明") and not redact.word_bound("A1")
    assert redact.numeric("12") and redact.numeric("7") and not redact.numeric("123") and not redact.numeric("1a")


def test_every_library_caption_is_an_identifier_caption():
    for lab in LABELS:
        words = {w.strip("-").casefold() for w in lab["name"].replace("-", " ").split()}
        assert words & redact.CAPTIONS, lab["name"]
    assert {"name", "ssn", "tin", "account", "address", "recipient", "payer", "employee", "id",
            "street", "city", "zip"} <= redact.CAPTIONS


def test_a_short_word_inside_a_longer_one_is_left_and_anywhere_else_hidden(tmp_path):
    lines = [(40, 60, "Sleepy Leeds LEEWARD Fleet"),               # inside longer words: left
             (40, 80, "Paid to Lee on account"),                   # a word in running text
             (40, 100, "NameLee LeeSmith (LEE) Q.J."),             # lower then upper case: two words
             (40, 120, "Signed 2Lee")]
    assert _hidden(tmp_path, lines, Rules(["Lee", "Q.J."], [])) == ["(LEE)", "2Lee", "Lee", "LeeSmith", "NameLee", "Q.J."]


def test_a_short_word_running_into_another_span_is_hidden(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    writer = pymupdf.TextWriter(page.rect)
    writer.append((40, 60), "Paid Lee", font=pymupdf.Font("helv"), fontsize=9)
    writer.append(writer.last_point, "ds now", font=pymupdf.Font("tiro"), fontsize=9)
    writer.write_text(page)
    assert len(find_terms(page, Rules(["Lee"], []))) == 1


def test_longer_and_uncased_letters_are_hidden_wherever_found(tmp_path):
    lines = [(40, 60, "NameCasey JORDANSAMPLE SmithJordan")]
    text, _ = _copy(tmp_path, lines, Rules(["Casey", "Jordan"], []))
    assert "Casey" not in text and "JORDAN" not in text and "SmithJordan" not in text
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((40, 60), "姓名李明", fontname="china-s", fontsize=9)
    assert len(find_terms(page, Rules(["李明"], []))) == 1


def test_a_short_number_standing_on_its_own_needs_a_caption_or_a_neighbour(tmp_path):
    lines = [(40, 60, "Acct:47"),                          # its caption run on into it
             (40, 120, "e Employee's ID"), (40, 134, "47"),   # the caption just above
             (40, 300, "47"),                              # no caption: left printed
             (40, 400, "47"), (40, 414, "1 Address"),      # a caption below it does not count
             (40, 500, "47"), (400, 500, "Account"),       # a caption too far along its line
             (40, 600, "47 Jordan")]                       # beside another string of the rules
    assert _hidden(tmp_path, lines, Rules(["47", "Jordan"], [])) == ["47", "47", "Acct:47", "Jordan"]
    # a label found it: no caption needed
    assert len(_hidden(tmp_path, lines, Rules(["47"], [], found=["47"]))) == 6


def test_two_digits_are_never_hidden_in_an_amount_a_date_or_a_line_number(tmp_path):
    lines = [(40, 60, "Wages 1,212.12"), (40, 80, "Paid 4/12/2026 and 12/31"), (40, 100, "Fee $12"),
             (40, 120, "Line 12"), (40, 140, "Interest 12.50 Ref 12-34"), (40, 160, "Code 12a"),
             (40, 300, "Account no. 12")]
    assert _hidden(tmp_path, lines, Rules(["12"], [])) == ["12"]


def test_every_pattern_match_is_hidden_wherever_it_is_found(tmp_path):
    lines = [(40, 60, "SSNs 123-45-6789,987-65-4321"), (40, 80, "EIN 12-3456789,2024"),
             (40, 100, "Paid to $ 12-3456789"), (40, 120, "Call 555-010-0199x12"),
             (40, 140, "SSN XXX-XX-6789A"), (40, 160, "Total 112-3456789-00")]
    rules = Rules([], [PATTERN["ssn"], PATTERN["ein"], PATTERN["telephone"], PATTERN["ssn-masked"]])
    text, _ = _copy(tmp_path, lines, rules)
    for gone in ("6789", "4321", "3456789", "0199"):
        assert gone not in text


def test_a_literal_with_a_digit_is_hidden_wherever_it_is_found(tmp_path):
    lines = [(40, 60, "XXXXX6789 x6789 000-00-6789 4455-6789"), (40, 80, "Ref 4321-88 and x4321"),
             (40, 100, "Boston MA 02139-4307"), (40, 120, "Account number"), (40, 134, "02139"),
             (40, 160, "Unit 12B7 Unit 12BC 9Unit 12B")]
    text, done = _copy(tmp_path, lines, Rules(["6789", "4321", "02139", "Unit 12B"], [], found=["4321"]))
    for gone in ("6789", "4321", "02139", "12B"):
        assert gone not in text
    assert done["still_matching"] == []


def test_an_ssn_is_hidden_however_its_digits_are_printed(tmp_path):
    lines = [(40, 60, "SSN 123 45 6789"), (40, 80, "Also 123456789"), (40, 100, "TIN 12 3456789"),
             (40, 120, "123"), (64, 120, "|"), (72, 120, "45"), (90, 120, "|"), (98, 120, "6789"),
             (40, 140, "JOSÉ PÉREZ")]
    text, _ = _copy(tmp_path, lines, Rules(["123-45-6789", "José Pérez"], []))
    for gone in ("6789", "123456789", "JOS", "PÉREZ"):
        assert gone not in text


def test_true_identifiers_are_still_hidden(tmp_path):
    def comb(x, y, digits):
        return [(x + 12 * i, y, d) for i, d in enumerate(digits)]
    lines = ([(40, 60, "Social security number 900-11-2222"), (40, 80, "Casey"), (40, 92, "Example went"),
              (40, 120, "12 Sample Road, Anytown, NY 10001"), (40, 160, "Your SSN")]
             + comb(40, 174, "900280013") + [(40, 220, "Acct#123456789 ACCT987654321"),
                                             (40, 240, "EXAMPLE,CASEY and Casey's")])
    rules = Rules(["Casey Example", "12 Sample Road, Anytown, NY 10001", "900-28-0013", "123456789",
                   "987654321", "Casey"], [PATTERN["ssn"]])
    text, _ = _copy(tmp_path, lines, rules)
    for gone in ("900-11-2222", "Casey", "CASEY", "Example went", "Sample Road", "123456789", "987654321"):
        assert gone not in text
    assert "9\n0\n0\n2" not in text


def test_a_value_under_a_caption_printed_into_its_box_is_hidden(tmp_path):
    # the caption's line overlaps the value's: its edges are read on the value's own line
    lines = [(52, 307, "15  State   Employer's state ID no."), (54, 313, "GA   Lee"),
             (342, 180, "Customer TIN (intake reference)"), (344, 186, "Lee")]
    assert len(_hidden(tmp_path, lines, Rules(["Lee"], []))) == 2


def test_a_short_word_over_two_lines_is_judged_at_its_true_ends(tmp_path):
    make_pdf(tmp_path / "two.pdf", [(40, 60, "Paid to Q."), (40, 72, "J. and more"),
                                    (40, 100, "Re: Q."), (40, 112, "J.Kline fees")])
    with pymupdf.open(tmp_path / "two.pdf") as doc:
        text = redact._Text(doc[0])
        assert [len(h) for h, whole in redact._hits(text, "Q. J.")] == [2, 2]
        assert len(redact._places(text, "Q. J.", False)) == 4


def test_places_whose_edges_are_misread_are_all_hidden(tmp_path, monkeypatch):
    # the page's text says the word stands on its own; a misread of its edges never leaves it
    monkeypatch.setattr(redact._Text, "edges", lambda self, box, value="": {
        "before": "ab", "after": "cd", "inner": "xx", "read": redact._compact(value),
        "cut_before": False, "cut_after": False})
    assert _hidden(tmp_path, [(40, 100, "Name Lee")], Rules(["Lee"], [])) == ["Lee"]
    # where the text says it is inside a longer word, nothing is hidden
    assert _hidden(tmp_path, [(40, 60, "Leeds")], Rules(["Lee"], [])) == []


def test_a_place_read_in_part_or_not_read_is_hidden(tmp_path):
    make_pdf(tmp_path / "page.pdf", [(40, 60, "Lee")])
    with pymupdf.open(tmp_path / "page.pdf") as doc:
        text = redact._Text(doc[0])
        box = doc[0].search_for("Lee")[0]
        assert text.edges(pymupdf.Rect(300, 300, 320, 310)) is None
        assert text.edges(box, "Lee")["read"] == "lee" and text.edges(box, "Casey") is None
        assert text.edges(pymupdf.Rect(box.x0 - 0.5, box.y0, box.x0 + 0.5, box.y1)) is None   # between characters
        half = pymupdf.Rect(box.x0, box.y0, (box.x0 + box.x1) / 2, box.y1)
        text.search = lambda value: [half, half + (40, 0, 40, 0)]
        # the first read in part, the second (no character read in it) taken as whole and kept
        assert [whole for _, whole in redact._hits(text, "Lee")] == [False, True]
        assert len(redact._places(text, "Lee", False)) == 2


def test_the_check_after_saving_reads_the_copy_on_its_own(tmp_path):
    # an SSN printed a digit to a box too far apart for a search to join: nothing can be hidden,
    # and the check after saving, reading the copy on its own, finds it: the copy is never
    # written (nor copied over as matching nothing)
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "return.pdf",
             [(40, 60, "Your SSN")] + [(40 + 40 * i, 80, d) for i, d in enumerate("900280013")])
    [done] = redact_folder(tmp_path, Rules(["900-28-0013"], []))["files"]
    assert done["status"] == "not written" and "still printed in the copy, on page 1" in done["reason"], done
    assert "900" not in done["reason"]
    # through redact_pdf too, with a pattern still in the copy's text
    make_pdf(tmp_path / "two.pdf", [(40, 60, "Lee in Leeds"), (40, 80, "Code 12 4/12")])
    done = redact_pdf(tmp_path / "two.pdf", tmp_path / "two-copy.pdf", Rules(["Lee", "12", "Leeds"], []))
    assert done["still_matching"] == []
    assert "Leeds" not in text_of(tmp_path / "two-copy.pdf")


def test_a_file_where_a_rule_is_found_only_inside_words_is_not_copied_over(tmp_path):
    text, done = _copy(tmp_path, [(40, 60, "Leeds Branch 1,212.12")], Rules(["Lee", "12"], []))
    assert done["status"] == "written" and done["redactions"] == 0 and done["still_matching"] == []
    assert "Leeds Branch" in text and "1,212.12" in text


def test_left_in_a_files_strings_follow_the_same_shapes():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((40, 60), "Nothing here", fontsize=9)
    xref = page.get_contents()[0]
    base = doc.xref_stream(xref)

    def found(chunk, literals):
        doc.update_stream(xref, base + chunk)
        return [x["text"] for x in redact.found_in(doc, Rules(literals, []))]
    assert found(b"\nBT (Leeds 1,212.12 $12 4/12) Tj <004C0065006500640073> Tj ET\n", ["Lee", "12"]) == []
    assert found(b"\nBT (Lee) Tj ET\n", ["Lee"]) == ["Lee"]
    assert found(b"\nBT <004C00650065002C> Tj ET\n", ["Lee"]) == ["Lee"]        # UTF-16
    assert found(b"\nBT (Box 12) Tj ET\n", ["12"]) == ["12"]
    assert found(b"\nBT (Casey Examples XUnit 4417) Tj ET\n", ["Casey Example", "Unit 4417"]) == [
        "Casey Example", "Unit 4417"]


def test_a_page_is_made_searchable_once(tmp_path, monkeypatch):
    make_pdf(tmp_path / "page.pdf", [(40, 60, "Name Lee 12 Casey Example 900-11-2222")])
    made = []
    real = pymupdf.Page.get_textpage
    monkeypatch.setattr(pymupdf.Page, "get_textpage", lambda self, *a, **kw: made.append(1) or real(self, *a, **kw))
    with pymupdf.open(tmp_path / "page.pdf") as doc:
        made.clear()
        find_terms(doc[0], Rules(["Lee", "12", "Casey Example", "Example", "Nobody"], [PATTERN["ssn"]]))
        assert len(made) <= 4          # text, words, the search, characters: not one a rule
