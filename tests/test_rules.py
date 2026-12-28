# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""The rules ytax-paperwork knows by name (`library`), the sample rules file, label rules, and where a
match is painted on a tilted scan. Synthetic documents only."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pymupdf
import pytest

from ytax_paperwork import library, redact
from ytax_paperwork.redact import Rules, match_boxes, parse_rules, redact_folder
from ytax_paperwork.suggest import suggest
from ytax_paperwork.words import group_lines, read_pages, words_from_ocr

from test_redact import make_pdf, text_of

SAMPLE = Path(__file__).resolve().parents[1] / "pii-rules-sample.json"
FIGURES = ("43,780.00", "(1,200.00)", "12/31/2025", "2025-12-31", "12345", "12345-6789", "1545-0115",
           "OMB No. 1545-0112", "Box 12a", "4,100")


def test_every_pattern_finds_its_example_and_no_figure():
    for p in library.PATTERNS:
        shape = re.compile(p["regex"], re.IGNORECASE)
        assert shape.fullmatch(p["example"]), p["id"]
        for figure in FIGURES:
            assert not shape.search(figure), (p["id"], figure)


def test_a_toll_free_number_is_not_a_persons_telephone():
    phone = re.compile(next(p["regex"] for p in library.PATTERNS if p["id"] == "telephone"))
    assert phone.search("Call (555) 010-0199 today") and phone.search("555-010-0199")
    assert not phone.search("Questions? (800) 555-0100") and not phone.search("888-555-0100")


def test_find_looks_for_every_label_and_the_find_patterns():
    assert all(library.ANY_LABEL.search(lab["name"]) for lab in library.LABELS)
    for caption in ("RECIPIENT'S name", "CUSTOMER NAME, ADDRESS", "Payer's TIN", "Account number (see instructions)",
                    "Control number", "Telephone no.", "E-mail", "city or town, state", "Employee's SSN"):
        assert library.label_of(caption), caption
    assert library.label("member id")["compiled"].search("MEMBER ID")
    assert library.label("Name")["id"] == "name" and library.label("NAME")["regex"] == r"\bname\b"


def test_the_sample_rules_file_holds_every_rule_by_name_and_made_up_strings():
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    assert data["configured"] is False                       # a sample is edited before it is used
    with pytest.raises(ValueError):
        parse_rules(data)
    rules = parse_rules(data, require_configured=False)
    assert rules.labels == [lab["name"] for lab in library.LABELS]
    assert rules.sources == [p["regex"] for p in library.PATTERNS]
    assert "Jordan Sample" in rules.literals


def test_labels_are_kept_and_checked_like_the_other_rules():
    assert parse_rules({"configured": True, "labels": ["Name"]}).labels == ["Name"]
    with pytest.raises(ValueError):
        parse_rules({"configured": True, "labels": [" "]})
    with pytest.raises(ValueError):
        parse_rules({"configured": True, "literals": [], "patterns": [], "labels": []})


STATEMENT = [
    (40, 60, "PAYER'S name, street address, city or town"),
    (40, 74, "Example Savings Bank"),
    (40, 88, "100 Bank Plaza, Springfield, ST 00000"),
    (320, 60, "RECIPIENT'S name"),
    (320, 74, "Jordan Sample"),
    (320, 88, "Riley Sample"),
    (320, 102, "17 Example Lane"),
    (40, 140, "Name: Avery Example"),
    (40, 180, "1 Interest income"),
    (40, 194, "321.09"),
]


def test_a_label_rule_hides_what_is_printed_for_it_and_never_the_payers(tmp_path):
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "Jordan Sample 1099-INT.pdf", STATEMENT)
    [done] = redact_folder(tmp_path, Rules([], [], ["Name"]))["files"]
    assert done["status"] == "written", done
    assert done["output"] == "REDACTED 1099-INT.pdf"           # the label's values hide the name too
    text = text_of(tmp_path / "redacted" / done["output"])
    assert "Jordan" not in text and "Riley" not in text and "Avery" not in text
    assert "Example Savings Bank" in text and "321.09" in text and "RECIPIENT'S name" in text


def test_a_found_value_names_the_rule_that_found_it(tmp_path):
    make_pdf(tmp_path / "w2.pdf", STATEMENT + [(320, 140, "Recipient's TIN 900-28-0013"),
                                              (320, 160, "Reference 900-28-0014")])
    found = {s.value: s.rule for s in suggest([tmp_path / "w2.pdf"], ocr="never")}
    assert found["Jordan Sample"] == "label:name" and found["Avery Example"] == "label:name"
    assert found["900-28-0013"] == "label:id-number"            # printed beside its label
    assert found["900-28-0014"] == "pattern:ssn"                # no label: found by its shape


def test_a_number_printed_beside_its_label_is_hidden_by_the_label(tmp_path):
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "statement.pdf", [
        (40, 60, "Account No. 4417-2290-31"), (40, 80, "ACCOUNT NUMBER"), (160, 80, "77120044"),
        (40, 100, "Account Type   Account Number   Deposit ID"), (40, 140, "1 Interest income"),
        (40, 154, "321.09")])
    [done] = redact_folder(tmp_path, Rules([], [], ["Account number"]))["files"]
    assert done["status"] == "written", done
    text = text_of(tmp_path / "redacted" / done["output"])
    assert "4417" not in text and "77120044" not in text
    assert "Deposit ID" in text and "321.09" in text


def _tilted(lines, degrees, img_w=2400, img_h=3200, line_h=36, char_w=22):
    """OCR line boxes as PP-OCR returns them for a page photographed at a tilt: corners
    top-left, top-right, bottom-right, bottom-left, turned `degrees` about the picture's centre."""
    turn = math.radians(degrees)
    cx, cy = img_w / 2, img_h / 2

    def rot(x, y):
        return (cx + (x - cx) * math.cos(turn) - (y - cy) * math.sin(turn),
                cy + (x - cx) * math.sin(turn) + (y - cy) * math.cos(turn))
    boxes = []
    for x, y, text in lines:
        w = len(text) * char_w
        boxes.append([rot(x, y), rot(x + w, y), rot(x + w, y + line_h), rot(x, y + line_h)])
    return boxes, [t for _, _, t in lines]


def test_a_match_on_a_tilted_photo_is_painted_where_its_ink_is():
    # the reading levels a tilted page so its rows line up; the picture itself is not turned, so
    # the paint must go where the words are in it (seen 2026-10-24: letters left at a box's edge)
    lines = [(1500, 300, "CUSTOMER NAME, ADDRESS"), (1500, 345, "JORDAN SAMPLE"), (1500, 390, "RILEY SAMPLE"),
             (1500, 435, "17 EXAMPLE LANE"), (200, 2800, "1 Interest income 321.09"),
             (200, 2850, "4 Federal income tax withheld 0.00")]
    boxes, texts = _tilted(lines, 1.5)
    w_pt, h_pt = 2400 * 72 / 300, 3200 * 72 / 300
    words = group_lines(words_from_ocr(boxes, texts, 2400, 3200, w_pt, h_pt))
    [painted] = match_boxes(words, Rules(["Jordan Sample"], []))
    s = w_pt / 2400
    for x, y in boxes[1]:
        assert painted[0] <= x * s <= painted[2] and painted[1] <= y * s <= painted[3], (x * s, y * s, painted)
    # and no further down than a third of a line into the next
    assert painted[3] < max(y for _, y in boxes[2]) * s


def test_two_lines_a_tall_box_joins_are_each_searched():
    # a Form W-2's box 12 code printed upright beside the employee's address joins its two lines, and
    # their words are mixed across the page: the street given to hide stayed readable (seen 2026-12-27)
    def box(x, top, w, bottom):
        return [(x, top), (x + w, top), (x + w, bottom), (x, bottom)]
    boxes = [box(40, 207, 130, 217.6), box(40, 217.2, 90, 227.5), box(300, 209.6, 20, 216.8), box(425, 211.6, 8, 227.9)]
    texts = ["26 Example Birch Street, Apt 2", "Anytown, ST 00000", "plan", "Code"]
    words = group_lines(words_from_ocr(boxes, texts, 612, 792, 612, 792), ocr=True)
    assert len({w.line_no for w in words}) == 1                       # the case this is about
    for given, at in (("26 Example Birch Street, Apt 2", 0), ("Anytown, ST 00000", 1)):
        [painted] = match_boxes(words, Rules([given], []))
        (x0, top), _, (x1, bottom), _ = boxes[at]
        assert painted[0] <= x0 and painted[1] <= top and painted[2] >= x1 - 1 and painted[3] >= bottom


def test_a_label_rule_hides_a_photos_whole_block(tmp_path):
    # every line printed under the caption goes, however many names it holds (OCR runs here)
    pytest.importorskip("rapidocr")
    (tmp_path / "originals").mkdir()
    lines = [(320, 60, "CUSTOMER NAME, ADDRESS"), (320, 74, "JORDAN SAMPLE"), (320, 88, "RILEY SAMPLE"),
             (320, 102, "17 EXAMPLE LANE"), (320, 116, "SPRINGFIELD ST 00000"),
             (40, 180, "1 Interest income"), (40, 194, "321.09"), (40, 220, "2 Early withdrawal penalty"),
             (40, 234, "0.00")]
    make_pdf(tmp_path / "statement.pdf", lines)
    with pymupdf.open(tmp_path / "statement.pdf") as doc:
        doc[0].get_pixmap(dpi=200).save(tmp_path / "originals" / "statement.png")
    [done] = redact_folder(tmp_path, Rules([], [], ["Name", "Address"]))["files"]
    assert (done["status"], done["kind"]) == ("written", "scan"), done
    from ytax_paperwork.words import read_pages
    text = " ".join(w.text for page in read_pages(tmp_path / "redacted" / done["output"]) for w in page.words)
    assert "SAMPLE" not in text.upper() and "EXAMPLE" not in text.upper()
    assert "321.09" in text


def _tagged(path, lines=STATEMENT, alt="Jordan Sample"):
    """A synthetic tagged PDF: the first text wrapped in marked content whose ActualText and Alt
    hold `alt`, and a structure tree holding it again."""
    make_pdf(path.with_suffix(".plain.pdf"), lines)
    doc = pymupdf.open(path.with_suffix(".plain.pdf"))
    page = doc[0]
    xref = page.get_contents()[0]
    raw = doc.xref_stream(xref)
    i, j = raw.index(b"BT"), raw.index(b"ET") + 2
    raw = (raw[:i] + f"/Span <</MCID 0 /ActualText ({alt}) /Alt ({alt})>> BDC ".encode() + raw[i:j]
           + b" EMC" + raw[j:])
    doc.update_stream(xref, raw)
    elem, root = doc.get_new_xref(), doc.get_new_xref()
    doc.update_object(elem, f"<< /Type /StructElem /S /P /Alt ({alt}) /K 0 /Pg {page.xref} 0 R >>")
    doc.update_object(root, f"<< /Type /StructTreeRoot /K [{elem} 0 R] >>")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    doc.xref_set_key(page.xref, "StructParents", "0")
    doc.save(path)
    doc.close()
    path.with_suffix(".plain.pdf").unlink()


def test_a_tagged_pdf_is_redacted_with_its_tags_taken_off(tmp_path):
    # most bank and brokerage statements are tagged; a tag's alternate text can hold the name
    (tmp_path / "originals").mkdir()
    _tagged(tmp_path / "originals" / "statement.pdf",
            [(40, 60, "PAYER'S name"), (40, 74, "Example Savings Bank"), (320, 60, "RECIPIENT'S name"),
             (320, 74, "Jordan Sample"), (40, 180, "1 Interest income"), (40, 194, "321.09")],
            alt="Jordan Sample")
    [done] = redact_folder(tmp_path, Rules([], [], ["Name"]))["files"]
    assert (done["status"], done["untagged"]) == ("written", True), done
    data = (tmp_path / "redacted" / done["output"]).read_bytes()
    with pymupdf.open(tmp_path / "redacted" / done["output"]) as doc:
        assert not redact.left_in(doc, Rules(["Jordan Sample"], []))
        assert doc.xref_get_key(doc.pdf_catalog(), "StructTreeRoot")[0] == "null"
    assert b"Jordan" not in data and "321.09" in text_of(tmp_path / "redacted" / done["output"])


def test_text_left_in_a_files_structure_is_found():
    doc = pymupdf.open()
    doc.new_page()
    x = doc.get_new_xref()
    doc.update_object(x, "<< /Alt (Jordan Sample) >>")
    assert redact.left_in(doc, Rules(["jordan sample"], []))
    doc.update_object(x, "<< /Alt <FEFF004A006F007200640061006E> >>")       # "Jordan" in UTF-16, as hex
    assert redact.left_in(doc, Rules(["Jordan"], []))
    assert not redact.left_in(doc, Rules(["Riley"], []))


def _form(path):
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((40, 60), "e Employee's name", fontsize=9)
    page.insert_text((320, 60), "1 Wages, tips, other comp.", fontsize=9)
    for name, rect, value in (("name", (40, 66, 250, 80), "Jordan Sample"), ("wages", (320, 66, 450, 80), "51,200.00")):
        w = pymupdf.Widget()
        w.field_type, w.field_name, w.rect, w.field_value, w.text_fontsize = (
            pymupdf.PDF_WIDGET_TYPE_TEXT, name, pymupdf.Rect(rect), value, 9)
        page.add_widget(w)
    doc.save(path)
    doc.close()


def test_a_fillable_form_is_flattened_then_redacted_and_find_reads_its_fields(tmp_path):
    (tmp_path / "originals").mkdir()
    _form(tmp_path / "originals" / "w2 form.pdf")
    found = {s.value for s in suggest([tmp_path / "originals" / "w2 form.pdf"], ocr="never")}
    assert "Jordan Sample" in found
    [done] = redact_folder(tmp_path, Rules([], [], ["Name"]))["files"]
    assert (done["status"], done["flattened"]) == ("written", True), done
    text = text_of(tmp_path / "redacted" / done["output"])
    assert "Jordan" not in text and "51,200.00" in text
    assert not list(tmp_path.glob(".ytax-paperwork-flattened-*"))                  # its working file is gone


def test_only_a_file_no_rule_matches_is_copied_over(tmp_path):
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "nothing.pdf", [(40, 60, "1 Interest income"), (40, 74, "321.09")])
    layered = pymupdf.open()
    layered.new_page().insert_text((40, 60), "Jordan Sample", fontsize=9)
    layered.add_ocg("hidden layer")
    layered.save(tmp_path / "originals" / "layered.pdf")
    files = {f["original"]: f for f in redact_folder(tmp_path, Rules(["Jordan Sample"], []))["files"]}
    assert files["nothing.pdf"]["status"] == "copied"
    assert files["layered.pdf"]["status"] == "not written" and "layers" in files["layered.pdf"]["reason"]
    assert sorted(p.name for p in (tmp_path / "redacted").iterdir()) == ["nothing.pdf"]


RETURN_HEAD = [
    (40, 60, "Your first name and middle initial"), (242, 60, "Last name"),
    (40, 72, "CASEY Q"), (242, 72, "EXAMPLE"),
    (40, 96, "Home address (number and street). If you have a P.O. box, see instructions."),
    (422, 96, "Apt. no."),
    (40, 108, "17 MADEUP LANE"), (436, 108, "4B"),
    (40, 132, "City, town, or post office. If you have a foreign address, also complete spaces below."),
    (342, 132, "State"), (407, 132, "ZIP code"),
    (40, 144, "SAMPLETOWN"), (366, 144, "ST"), (424, 144, "00001"),
    (40, 300, "Firm's address"), (300, 300, "Firm's EIN"),
    (40, 312, "1 MADEUP PLAZA, SAMPLETOWN"),
    (40, 326, "10/15"),
]


def test_a_returns_name_and_address_are_found_under_captions_that_carry_an_instruction(tmp_path):
    # a Form 1040's own layout, made-up values: the address captions end in an instruction
    # sentence, the ZIP code has its own caption, and the paid preparer's firm is not the person's
    make_pdf(tmp_path / "return.pdf", RETURN_HEAD)
    found = {s.value for s in suggest([tmp_path / "return.pdf"])}
    assert {"CASEY Q", "EXAMPLE", "17 MADEUP LANE", "SAMPLETOWN", "00001"} <= found
    labelled = Rules([], [], ["Name", "Address"]).for_pages(read_pages(tmp_path / "return.pdf"))
    assert "00001" in labelled.literals and "17 MADEUP LANE" in labelled.literals
    assert not {"1 MADEUP PLAZA, SAMPLETOWN", "10/15"} & set(labelled.literals)


def _one_to_a_box(x, y, digits):
    return [(x + 12 * i, y, d) for i, d in enumerate(digits)]


def test_nine_digits_printed_one_to_a_box_are_found_and_hidden(tmp_path):
    # a fillable form's SSN field prints each digit in its own box: a word apiece, which a text
    # search does not join
    lines = ([(40, 60, "Your first name and middle initial"), (470, 60, "Your social security number"),
              (40, 72, "CASEY Q")] + _one_to_a_box(472, 72, "900280013")
             + [(40, 120, "Wages"), (472, 120, "7"), (484, 120, "41,770")])
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "return.pdf", lines)
    [found] = [s for s in suggest([tmp_path / "originals" / "return.pdf"]) if s.value == "900280013"]
    assert found.kind == "ID number" and "900-28-0013" in found.variants
    assert "900280013" in Rules([], [], ["Social security number"]).for_pages(
        read_pages(tmp_path / "originals" / "return.pdf")).literals
    [done] = redact_folder(tmp_path, Rules(["900-28-0013"], []))["files"]
    assert done["status"] == "written" and done["still_matching"] == []
    words = [w[4] for w in pymupdf.open(tmp_path / "redacted" / done["output"])[0].get_text("words")]
    assert not {"9", "2", "8", "3"} & set(words)                # every digit of it hidden
    assert "7" in words and "41,770" in words                     # the figures beside it kept


def test_a_foreign_country_names_caption_takes_nothing_below_it(tmp_path):
    # the column under "Foreign country name" runs into the filing status; it names no person
    make_pdf(tmp_path / "return.pdf", [(40, 60, "Foreign country name"), (40, 80, "Filing Status"),
                                       (100, 80, "Single")])
    assert not Rules([], [], ["Name"]).for_pages(read_pages(tmp_path / "return.pdf")).literals


def test_a_date_of_yours_is_hidden_however_it_is_written(tmp_path):
    """2026-11-05: a date of birth was in the strings as eight digits and printed elsewhere one
    part to a box, `MM DD YYYY`; it is hidden in both now (made-up date)."""
    from test_redact import make_pdf, text_of
    assert Rules(["04121980"], []).literals == [
        "04121980", "04/12/1980", "04-12-1980", "04 12 1980", "4/12/1980", "4-12-1980", "4 12 1980"]
    assert Rules(["4-12-80", "Jordan Sample"], []).literals == ["4-12-80", "Jordan Sample"]   # no 4-digit year
    assert "04 12 1980" not in Rules(["04121980"], [], keep=["04 12 1980"]).literals
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "return.pdf",
             [(180, 90, "04"), (202, 90, "12"), (224, 90, "1980"), (176, 100, "Your Date of Birth"),
              (40, 200, "Born 4/12/1980"), (40, 300, "1 Wages"), (40, 314, "51,200.00")])
    [done] = redact_folder(tmp_path, Rules(["04121980"], []))["files"]
    text = text_of(tmp_path / "redacted" / done["output"])
    assert "1980" not in text and "51,200.00" in text
