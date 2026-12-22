# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Every original ytax-paperwork refuses to redact, and the checks a copy passes before it is kept: each
refusal names its reason and leaves no copy. Synthetic documents only."""
from __future__ import annotations

import re

import pymupdf
import pytest

from ytax_paperwork import redact
from ytax_paperwork.redact import ReviewRequired, Rules, Unhidden, parse_rules, redact_folder, redact_pdf, redact_scan
from ytax_paperwork.words import Page, Word

from test_redact import make_pdf, text_of

NAME = Rules(["Casey Example"], [])


def _doc():
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((40, 60), "Casey Example", fontsize=9)
    page.insert_text((40, 74), "51,200.00", fontsize=9)
    return doc


def _refused(path, rules=NAME):
    with pytest.raises(ReviewRequired) as why:
        redact_pdf(path, path.with_name("copy.pdf"), rules)
    assert not path.with_name("copy.pdf").exists() and not path.with_name("copy.pending.pdf").exists()
    return str(why.value)


def test_an_encrypted_pdf_is_refused(tmp_path):
    _doc().save(tmp_path / "locked.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    assert "encrypted" in _refused(tmp_path / "locked.pdf")


def test_a_damaged_pdf_is_refused(tmp_path):
    data = re.sub(rb"startxref\s+\d+", b"startxref\n9", _doc().tobytes())
    (tmp_path / "damaged.pdf").write_bytes(data)
    assert "damaged" in _refused(tmp_path / "damaged.pdf")


def test_form_data_without_fields_is_refused(tmp_path):
    doc = _doc()
    form = doc.get_new_xref()
    doc.update_object(form, "<< /Fields [] >>")
    doc.xref_set_key(doc.pdf_catalog(), "AcroForm", f"{form} 0 R")
    doc.save(tmp_path / "form data.pdf")
    assert "AcroForm" in _refused(tmp_path / "form data.pdf")


def test_a_form_still_fillable_is_refused(tmp_path):
    doc = _doc()
    w = pymupdf.Widget()
    w.field_type, w.field_name, w.rect = pymupdf.PDF_WIDGET_TYPE_TEXT, "name", pymupdf.Rect(40, 80, 200, 94)
    doc[0].add_widget(w)
    doc.save(tmp_path / "fillable.pdf")
    assert "could not be flattened" in _refused(tmp_path / "fillable.pdf")


def test_an_xfa_form_is_refused_before_it_is_flattened(tmp_path):
    doc = _doc()
    form = doc.get_new_xref()
    doc.update_object(form, "<< /Fields [] /XFA (<xdp/>) >>")
    doc.xref_set_key(doc.pdf_catalog(), "AcroForm", f"{form} 0 R")
    doc.save(tmp_path / "xfa.pdf")
    with pytest.raises(ReviewRequired, match="XFA"):
        redact.flatten(tmp_path / "xfa.pdf", tmp_path / "flat.pdf")
    assert not (tmp_path / "flat.pdf").exists()
    assert not redact.is_form(tmp_path / "photo.jpg")


def test_layers_a_textless_page_and_unapplied_marks_are_refused(tmp_path):
    doc = _doc()
    doc.add_ocg("hidden layer")
    doc.save(tmp_path / "layered.pdf")
    assert "layers" in _refused(tmp_path / "layered.pdf")

    doc = _doc()
    doc.new_page()
    doc.save(tmp_path / "part scan.pdf")
    assert "page 2 has no text layer" in _refused(tmp_path / "part scan.pdf")

    doc = _doc()
    doc[0].add_redact_annot(pymupdf.Rect(40, 50, 120, 62))
    doc.save(tmp_path / "marked.pdf")
    assert "redaction marks" in _refused(tmp_path / "marked.pdf")


def test_a_copy_is_never_written_over(tmp_path):
    _doc().save(tmp_path / "w2.pdf")
    (tmp_path / "copy.pdf").write_bytes(b"a person's file")
    with pytest.raises(ReviewRequired, match="already exists"):
        redact_pdf(tmp_path / "w2.pdf", tmp_path / "copy.pdf", NAME)
    with pytest.raises(ReviewRequired, match="already exists"):
        redact_scan(tmp_path / "w2.pdf", tmp_path / "copy.pdf", NAME)
    assert (tmp_path / "copy.pdf").read_bytes() == b"a person's file"


def test_a_pattern_that_can_match_nothing_is_refused(tmp_path):
    _doc().save(tmp_path / "w2.pdf")
    # passes the empty-text check, but matches empty text after a letter
    assert "empty match" in _refused(tmp_path / "w2.pdf", parse_rules({"configured": True, "patterns": ["(?<=e)"]}))
    assert "empty match" in _refused(tmp_path / "w2.pdf", parse_rules({"configured": True, "patterns": [r"\n"]}))
    words = [Word(40, 50, 100, 62, "Casey Example", 9, 0)]
    with pytest.raises(ReviewRequired, match="empty match"):
        redact.match_boxes(words, parse_rules({"configured": True, "patterns": ["(?<=e)"]}))


def test_a_match_the_page_cannot_place_is_refused(tmp_path, monkeypatch):
    _doc().save(tmp_path / "w2.pdf")
    monkeypatch.setattr(pymupdf.Page, "search_for", lambda self, text, **kw: [])
    with pytest.raises(Unhidden, match="could not be found"):
        redact_pdf(tmp_path / "w2.pdf", tmp_path / "copy.pdf", Rules([], [r"Casey \w+"]))


def test_rules_of_the_wrong_shape_are_refused(tmp_path):
    for data, said in (({"literals": "Casey"}, "literals"), ({"patterns": [""]}, "patterns"),
                       ({"labels": [" "]}, "labels"), ({}, "At least one")):
        with pytest.raises(ValueError, match=said):
            parse_rules({"configured": True, **data})
    (tmp_path / "pii-rules.json").write_text('﻿{"configured": true, "literals": ["Casey"]}', encoding="utf-8")
    assert redact.load_rules(tmp_path / "pii-rules.json").literals == ["Casey"]
    assert NAME.for_pages([]) is NAME                       # no label rules: nothing to read for


def test_comments_are_removed_from_the_copy(tmp_path):
    doc = _doc()
    doc[0].add_text_annot((300, 60), "Casey Example's note")
    doc.save(tmp_path / "w2.pdf")
    done = redact_pdf(tmp_path / "w2.pdf", tmp_path / "copy.pdf", NAME)
    assert done["redactions"] == 1
    with pymupdf.open(tmp_path / "copy.pdf") as copy:
        assert not copy.has_annots()
    assert "Casey" not in text_of(tmp_path / "copy.pdf")


# the checks after saving, each shown to catch what it is there for: what the redaction or the
# scrub before it would have left, had either failed
@pytest.mark.parametrize("left, said", [
    ("attachment", "attachments"),
    ("xml", "XML metadata"),
    ("metadata", "document metadata"),
])
def test_the_copy_is_checked_after_saving(tmp_path, monkeypatch, left, said):
    doc = _doc()
    if left == "attachment":
        doc.embfile_add("note.txt", b"made-up attachment")
    elif left == "xml":
        doc.set_xml_metadata("<x:xmpmeta xmlns:x='adobe:ns:meta/'/>")
    elif left == "metadata":
        doc.set_metadata({"author": "A made-up author"})
    doc.save(tmp_path / "w2.pdf")
    monkeypatch.setattr(pymupdf.Document, "scrub", lambda self, **kw: None)
    assert said in _refused(tmp_path / "w2.pdf")


def test_a_copy_a_rule_still_matches_in_is_refused_with_the_page_named(tmp_path, monkeypatch):
    # what the redaction would have left on page 1, had it missed it there: a string of the rules
    # and an SSN refuse the copy, its page named, never the text; what a regular expression of
    # one's own matches is named in a copy kept, with the page and its kind
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page(width=612, height=792)
        page.insert_text((40, 60), "Casey Example", fontsize=9)
        page.insert_text((40, 74), "SSN 900-28-0013", fontsize=9)
    doc.save(tmp_path / "return.pdf")
    plan = redact.find_terms
    monkeypatch.setattr(redact, "find_terms", lambda page, rules, *over: [] if page.number == 0 else plan(page, rules, *over))
    from ytax_paperwork.library import PATTERNS
    rules = Rules(["Casey Example"], [PATTERNS[0]["regex"]])
    with pytest.raises(Unhidden, match="still printed in the copy, on page 1:") as refused:
        redact_pdf(tmp_path / "return.pdf", tmp_path / "copy.pdf", rules)
    assert "Casey" not in str(refused.value) and "0013" not in str(refused.value)
    assert not (tmp_path / "copy.pdf").exists() and not list(tmp_path.glob("*.pending.pdf"))
    done = redact_pdf(tmp_path / "return.pdf", tmp_path / "copy.pdf", Rules([], [r"SSN \d{3}"]))
    [kept] = done["still_matching"]
    assert kept["page"] == 1 and [(x["text"].casefold(), x["rule"]) for x in kept["left"]] == [
        ("ssn 900", "A regular expression of your own")], kept
    with pymupdf.open(tmp_path / "copy.pdf") as copy:
        assert "SSN 900" in copy[0].get_text() and "SSN 900" not in copy[1].get_text()


def test_what_a_label_found_is_named_as_that(tmp_path, monkeypatch):
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page(width=612, height=792).insert_text((40, 60), "Casey Example", fontsize=9)
    doc.save(tmp_path / "return.pdf")
    plan = redact.find_terms
    monkeypatch.setattr(redact, "find_terms", lambda page, rules, *over: [] if page.number == 1 else plan(page, rules, *over))
    rules = Rules(["Casey Example"], [], found=["Casey Example"])
    with pytest.raises(Unhidden, match="on page 2:"):
        redact_pdf(tmp_path / "return.pdf", tmp_path / "copy.pdf", rules)
    with pymupdf.open(tmp_path / "return.pdf") as doc:
        assert rules.left_on(doc[1]) == [{"text": "Casey Example", "rule": "What a label found"}]


def _photo(path):
    from PIL import Image
    Image.new("RGB", (850, 1100), "white").save(path, dpi=(100, 100))


def _read_as(*texts):
    return [Page(0, 612, 792, [Word(40, 50 + 14 * i, 200, 62 + 14 * i, t, 9, i) for i, t in enumerate(texts)], "OCR")]


def test_a_scan_is_refused_when_its_pages_and_reading_disagree_or_a_rule_still_matches(tmp_path, monkeypatch):
    from ytax_paperwork import words
    _photo(tmp_path / "photo.png")
    with pytest.raises(redact.NothingMatched):
        redact_scan(tmp_path / "photo.png", tmp_path / "a.pdf", NAME, _read_as("1 Interest income", "321.09"))
    with pytest.raises(ReviewRequired, match="could not be matched"):
        redact_scan(tmp_path / "photo.png", tmp_path / "b.pdf", NAME, _read_as("Casey Example") * 2)
    # the copy read again still names the person: refused, and no copy is left
    monkeypatch.setattr(words, "read_pages", lambda path, **kw: _read_as("Casey Example"))
    with pytest.raises(Unhidden, match="still matches"):
        redact_scan(tmp_path / "photo.png", tmp_path / "c.pdf", NAME, _read_as("Casey Example"))
    assert not list(tmp_path.glob("*.pdf"))


def test_a_persons_file_in_redacted_is_never_replaced_by_a_copy_over(tmp_path, monkeypatch):
    from ytax_paperwork import words
    (tmp_path / "originals").mkdir()
    _photo(tmp_path / "originals" / "interest.png")
    monkeypatch.setattr(words, "read_pages", lambda path, **kw: _read_as("1 Interest income", "321.09"))
    (tmp_path / "redacted").mkdir()
    (tmp_path / "redacted" / "interest.png").write_bytes(b"a person's file")
    [done] = redact_folder(tmp_path, NAME)["files"]
    # a scan no rule matches in is not copied over at all (what OCR reads can miss a name)
    assert done["status"] == "not written"
    assert "no rule matched" in done["reason"] and "not copied over" in done["reason"]
    assert (tmp_path / "redacted" / "interest.png").read_bytes() == b"a person's file"
    assert not (tmp_path / "redacted" / "interest.pdf").exists()


def test_a_copy_over_that_cannot_be_written_says_so(tmp_path, monkeypatch):
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "interest.pdf", [(40, 60, "1 Interest income"), (40, 74, "321.09")])

    def full(src, dest):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(redact.shutil, "copyfile", full)
    [done] = redact_folder(tmp_path, NAME)["files"]
    assert done["status"] == "not written" and "could not be copied (No space left on device)" in done["reason"]


def test_an_error_never_shows_its_text(tmp_path, monkeypatch):
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "w2.pdf")

    def broken(src, dest, rules, on_part=None):
        raise KeyError("Casey Example")
    monkeypatch.setattr(redact, "redact_pdf", broken)
    [done] = redact_folder(tmp_path, NAME)["files"]
    assert done == {**done, "status": "not written", "reason": "it could not be processed (KeyError)"}
    assert "Casey" not in str(done)


def test_no_originals_folder_is_no_originals(tmp_path):
    assert redact.originals(tmp_path) == []
    assert redact_folder(tmp_path, NAME)["files"] == []


def test_a_box_keeps_off_a_figure_on_another_line_and_takes_one_on_its_own():
    class Sheet:
        def get_text(self, kind):
            return [(100, 50, 140, 60, "41,770.30"), (300, 50, 340, 60, "024")]
    cut_at, took_at = [], []
    kept, cut = redact.protect_figures(Sheet(), [(60, 55, 120, 65), (310, 50, 380, 60)],
                                       ["Jordan Sample"], cut_at, took_at)
    # under the amount: trimmed in height, its whole width kept
    assert cut == 1 and cut_at == [0] and kept[0].y0 > 60 and (kept[0].x0, kept[0].x1) == (60, 120)
    # over the figure on its own line: hidden whole, the figure with it
    assert took_at == [1] and tuple(kept[1]) == (310, 50, 380, 60)


def test_a_box_over_a_figure_below_is_cut_back_and_one_cut_to_nothing_is_dropped():
    class Sheet:
        def get_text(self, kind):
            return [(100, 62, 140, 72, "41,770.30"), (300, 45, 340, 56, "1,250.00")]
    kept, cut = redact.protect_figures(Sheet(), [(60, 55, 120, 65), (290, 55, 350, 58)], ["Jordan Sample"])
    # the amount is on the line below: the box's bottom moves up off it; the thin box under the
    # second amount has no height left once kept off it, and is not drawn
    assert cut == 2 and len(kept) == 1 and kept[0].y1 < 62 and (kept[0].x0, kept[0].x1) == (60, 120)


def test_a_string_the_person_unticked_stays_printed_in_a_picture():
    words = [Word(40, 50, 120, 62, "900-11-2222", 9, 0)]
    assert redact.match_boxes(words, Rules([], [r"\d{3}-\d{2}-\d{4}"])) != []
    assert redact.match_boxes(words, Rules([], [r"\d{3}-\d{2}-\d{4}"], keep=["900-11-2222"])) == []


def test_left_in_has_nothing_to_look_for_without_strings():
    doc = pymupdf.open()
    doc.new_page()
    assert not redact.left_in(doc, Rules([], [r"\d{3}-\d{2}-\d{4}"]))
    x = doc.get_new_xref()
    doc.update_object(x, "<< /Alt <FEFF674E660E> >>")          # a name in letters no single byte holds
    assert redact.left_in(doc, Rules(["\u674e\u660e"], []))


def test_a_copy_whose_structure_still_holds_a_string_is_kept_and_names_it(tmp_path, monkeypatch):
    """2026-11-04: "a rule's text is still in the file's structure after redaction" refused the
    whole copy. It is kept now, and the report names each such string with the pages whose
    contents or form objects hold it, or as elsewhere in the file (a tag, no page draws it)."""
    from test_rules import _tagged
    _tagged(tmp_path / "statement.pdf", [(40, 60, "RECIPIENT'S name"), (40, 74, "Jordan Sample")])
    monkeypatch.setattr(redact, "untag", lambda doc: False)
    # the marked text's ActualText is read as the page's text by another reader (pdfium): with the
    # tags left on, that copy is refused (seen in review 2026-12-04)
    with pytest.raises(redact.Unhidden, match="another reading"):
        redact_pdf(tmp_path / "statement.pdf", tmp_path / "refused.pdf", Rules(["Jordan Sample"], []))
    # the same string only in the tag's alternate text, which no reader shows as the page's text:
    # the copy is kept, the string named with the page the tag names
    with pymupdf.open(tmp_path / "statement.pdf") as doc:
        xref = doc[0].get_contents()[0]
        doc.update_stream(xref, doc.xref_stream(xref).replace(b"/ActualText (Jordan Sample) ", b""))
        doc.save(tmp_path / "alt-only.pdf")
    done = redact_pdf(tmp_path / "alt-only.pdf", tmp_path / "copy.pdf", Rules(["Jordan Sample"], []))
    # the tag names page 1 as its page: taking page 1 out takes it out
    assert done["in_structure"] == [{"text": "Jordan Sample", "pages": [1], "elsewhere": False}]
    assert (tmp_path / "copy.pdf").exists()


def test_a_string_in_a_form_object_a_page_draws_is_named_with_that_page():
    doc = pymupdf.open()
    doc.new_page()
    page = doc.new_page()
    stamp = pymupdf.open()
    stamp.new_page(width=200, height=40).insert_text((5, 20), "Jordan Sample", fontsize=9)
    page.show_pdf_page(pymupdf.Rect(40, 40, 240, 80), stamp, 0)       # drawn as a form object
    page.clean_contents()
    doc = pymupdf.open("pdf", doc.tobytes())
    got = redact.found_in(doc, Rules(["Jordan Sample", "Riley Nobody"], []))
    assert [(x["text"], x["pages"]) for x in got] == [("Jordan Sample", [2])]


def test_a_page_with_nothing_to_hide_is_kept_as_it_is(tmp_path):
    doc = _doc()
    doc.new_page(width=612, height=792).insert_text((40, 60), "1 Interest income 321.09", fontsize=9)
    doc.save(tmp_path / "two pages.pdf")
    done = redact_pdf(tmp_path / "two pages.pdf", tmp_path / "copy.pdf", NAME)
    assert done["pages"] == 2 and "321.09" in text_of(tmp_path / "copy.pdf")


def test_a_picture_thinner_than_a_letter_is_never_read():
    assert redact._picture_words(None, pymupdf.Rect(0, 0, 100, 2)) == []


def test_the_pictures_are_checked_after_saving(tmp_path, monkeypatch):
    from test_redact import _pdf_with_pictures
    _pdf_with_pictures(tmp_path / "w2.pdf", ["logo"])
    with pymupdf.open(tmp_path / "w2.pdf") as doc:
        [logo] = redact._pictures(doc[0])
    monkeypatch.setattr(redact, "picture_plan", lambda page, rules: ([], [logo], False))
    # the marks are taken off and nothing applied: the picture stays drawn, as it was
    monkeypatch.setattr(pymupdf.Page, "apply_redactions",
                        lambda self, **kw: [self.delete_annot(a) for a in list(self.annots() or ())])
    # nothing is taken out of the copy for checking either (`_cover_left`): the name the page
    # reader names as left is not looked for again here
    monkeypatch.setattr(redact, "other_reading", lambda *a, **kw: [])
    monkeypatch.setattr(redact.Rules, "left_on", lambda self, page, *a: [])
    # 2026-11-04: a picture to take out that is still drawn keeps the copy, and is named by place
    done = redact_pdf(tmp_path / "w2.pdf", tmp_path / "copy.pdf", NAME)
    assert done["pictures_left"] == [{"page": 1, "part": "middle left", "from_left_in": 0.6,
                                      "from_top_in": 4.2, "width_in": 4.2, "height_in": 0.7,
                                      "blank": False}]
    assert (tmp_path / "copy.pdf").exists()
    (tmp_path / "copy.pdf").unlink()
    monkeypatch.setattr(redact, "picture_plan", lambda page, rules: ([pymupdf.Rect(40, 300, 60, 310)], [], True))
    monkeypatch.setattr(redact, "_picture_words", lambda page, box: [Word(40, 300, 200, 312, "Casey Example", 9, 0)])
    with pytest.raises(Unhidden, match="in a picture"):
        redact_pdf(tmp_path / "w2.pdf", tmp_path / "copy.pdf", NAME)


def test_two_originals_whose_names_hide_alike_both_get_a_copy(tmp_path):
    # Names that can sit side by side on every system (Windows does not tell `A.pdf` from `a.pdf`),
    # and whose copies differ only by case once the name is hidden: two files on Windows too.
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "Casey Example W-2.pdf")
    make_pdf(tmp_path / "originals" / "CaseyExample w-2.pdf")
    files = redact_folder(tmp_path, NAME)["files"]
    assert sorted(f["output"].lower() for f in files) == ["redacted w-2-2.pdf", "redacted w-2.pdf"]


def _form_dictionary(path, entries):
    doc = _doc()
    form = doc.get_new_xref()
    doc.update_object(form, f"<< /Fields [] {entries}>>")
    doc.xref_set_key(doc.pdf_catalog(), "AcroForm", f"{form} 0 R")
    doc.save(path)


def test_a_form_dictionary_with_no_fields_is_taken_off_and_the_copy_written(tmp_path):
    (tmp_path / "originals").mkdir()
    _form_dictionary(tmp_path / "originals" / "left behind.pdf", "")
    assert redact.is_form(tmp_path / "originals" / "left behind.pdf")
    [done] = redact_folder(tmp_path, NAME)["files"]
    assert done["status"] == "written" and "flattened" not in done, done
    with pymupdf.open(tmp_path / "redacted" / done["output"]) as copy:
        assert copy.xref_get_key(copy.pdf_catalog(), "AcroForm")[0] == "null"
    text = text_of(tmp_path / "redacted" / done["output"])
    assert "Casey" not in text and "51,200.00" in text


def test_an_xfa_form_with_no_fields_is_named_as_xfa_and_find_still_reads_its_page(tmp_path):
    from ytax_paperwork import suggest
    (tmp_path / "originals").mkdir()
    _form_dictionary(tmp_path / "originals" / "xfa.pdf", "/XFA (<xdp/>) ")
    [done] = redact_folder(tmp_path, NAME)["files"]
    assert done["status"] == "not written" and "XFA" in done["reason"], done
    [page] = suggest._read(tmp_path / "originals" / "xfa.pdf", "never")
    assert "51,200.00" in " ".join(w.text for w in page.words)


def _with_picture(path, image):
    import io
    doc = _doc()
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    doc[0].insert_image(pymupdf.Rect(40, 300, 340, 350), stream=buf.getvalue())
    doc.save(path)


def test_a_picture_left_blank_is_said_blank_and_one_that_shows_is_not(tmp_path):
    """2026-11-04: on a long return, pictures with no words of their own (scanned signatures,
    corner marks) were written back blank rather than taken off the page, and the copy was
    refused. Blank, a picture is said so; one still showing is named for the person to look at."""
    from PIL import Image, ImageDraw
    _with_picture(tmp_path / "blank.pdf", Image.new("1", (300, 50), 1))
    drawn = Image.new("1", (300, 50), 1)
    ImageDraw.Draw(drawn).line([(5, 45), (150, 5), (295, 40)], fill=0, width=3)
    _with_picture(tmp_path / "drawn.pdf", drawn)
    for name, blank in (("blank.pdf", True), ("drawn.pdf", False)):
        with pymupdf.open(tmp_path / name) as doc:
            [box] = redact._pictures(doc[0])
            assert redact._one_colour(doc, doc[0], box) is blank
            assert redact._one_colour(doc, doc[0], pymupdf.Rect(400, 600, 500, 700)) is False


def test_a_picture_that_cannot_be_read_is_not_said_blank(tmp_path, monkeypatch):
    from PIL import Image
    _with_picture(tmp_path / "blank.pdf", Image.new("1", (300, 50), 1))

    real = pymupdf.Pixmap

    def unreadable(*args):                       # a picture by its xref only; the page's own reads stand
        if len(args) == 2 and isinstance(args[1], int):
            raise ValueError("bad xref")
        return real(*args)
    with pymupdf.open(tmp_path / "blank.pdf") as doc:
        [box] = redact._pictures(doc[0])
        monkeypatch.setattr(pymupdf, "Pixmap", unreadable)
        assert redact._one_colour(doc, doc[0], box) is False


def test_a_pictures_place_is_the_part_of_the_page_and_inches_from_its_top_left():
    page = _doc()[0]
    assert redact.picture_place(page, pymupdf.Rect(562, 739, 577, 753), True) == {
        "page": 1, "part": "bottom right", "from_left_in": 7.8, "from_top_in": 10.3,
        "width_in": 0.2, "height_in": 0.2, "blank": True}
    assert redact.picture_place(page, pymupdf.Rect(89, 651, 519, 689), False)["part"] == "bottom centre"
    assert redact.picture_place(page, pymupdf.Rect(38, 34, 53, 48), False)["part"] == "top left"
    assert redact.picture_place(page, pymupdf.Rect(0, 0, 612, 792), False)["part"] == "middle centre"


def test_a_blank_picture_left_keeps_the_copy(tmp_path, monkeypatch):
    from PIL import Image
    make_pdf(tmp_path / "w2.pdf")
    with pymupdf.open(tmp_path / "w2.pdf") as doc:
        import io
        buf = io.BytesIO()
        Image.new("1", (300, 50), 1).save(buf, format="PNG")
        doc[0].insert_image(pymupdf.Rect(40, 300, 340, 350), stream=buf.getvalue())
        doc.saveIncr()
        [box] = redact._pictures(doc[0])
    monkeypatch.setattr(redact, "picture_plan", lambda page, rules: ([], [box], False))
    real = pymupdf.Page.apply_redactions

    def text_only(self, **kw):                       # the text hidden; the picture left drawn
        if kw.get("text") == pymupdf.PDF_REDACT_TEXT_NONE:
            return [self.delete_annot(a) for a in list(self.annots() or ())]
        return real(self, **kw)
    monkeypatch.setattr(pymupdf.Page, "apply_redactions", text_only)
    done = redact_pdf(tmp_path / "w2.pdf", tmp_path / "copy.pdf", NAME)
    assert [(x["page"], x["part"], x["blank"]) for x in done["pictures_left"]] == [(1, "middle left", True)]
    assert "Casey" not in text_of(tmp_path / "copy.pdf")


def test_a_picture_is_taken_out_whole_when_the_rules_say_so_and_a_painted_one_kept(tmp_path, monkeypatch):
    from test_redact import _pdf_with_pictures
    _pdf_with_pictures(tmp_path / "w2.pdf", ["logo", "Form W-2 Wage Statement"])
    with pymupdf.open(tmp_path / "w2.pdf") as doc:
        logo, form = redact._pictures(doc[0])
    painted = pymupdf.Rect(form.x0, form.y0, form.x0 + 30, form.y1)
    monkeypatch.setattr(redact, "picture_plan", lambda page, rules: ([painted], [logo], True))
    monkeypatch.setattr(redact, "_picture_words", lambda page, box: [])
    whole = Rules(["Casey Example"], [], blackout_pictures=True)
    done = redact_pdf(tmp_path / "w2.pdf", tmp_path / "copy.pdf", whole)
    assert (done["pictures_blacked_out"], done["pictures_left"]) == (True, [])
    with pymupdf.open(tmp_path / "copy.pdf") as doc:
        assert redact._pictures(doc[0]) == [form]           # the logo's object is gone; the form stays
    assert redact_pdf(tmp_path / "w2.pdf", tmp_path / "copy2.pdf", NAME)["pictures_blacked_out"] is False


def test_blackout_unreadable_pictures_is_true_or_false_and_kept_for_a_documents_labels():
    rules = parse_rules({"configured": True, "literals": ["Casey Example"], "labels": ["Name"],
                         "blackout_unreadable_pictures": True})
    assert (rules.blackout_pictures, rules.for_pages([]).blackout_pictures) == (True, True)
    assert parse_rules({"configured": True, "literals": ["Casey Example"]}).blackout_pictures is False
    with pytest.raises(ValueError, match="blackout_unreadable_pictures must be true or false"):
        parse_rules({"configured": True, "literals": ["Casey Example"], "blackout_unreadable_pictures": 1})


def test_a_picture_ocr_reads_no_words_in_is_taken_out_and_blacked_out(tmp_path, monkeypatch):
    """2026-11-04: `blackout_unreadable_pictures` takes each such picture out whole and covers its
    place black, so the copy shows where it was."""
    from test_redact import _pdf_with_pictures
    _pdf_with_pictures(tmp_path / "w2.pdf", ["logo"])
    with pymupdf.open(tmp_path / "w2.pdf") as doc:
        [logo] = redact._pictures(doc[0])
    monkeypatch.setattr(redact, "picture_plan", lambda page, rules: ([], [logo], False))
    done = redact_pdf(tmp_path / "w2.pdf", tmp_path / "copy.pdf",
                      Rules(["Casey Example"], [], blackout_pictures=True))
    assert (done["pictures_blacked_out"], done["pictures_left"]) == (True, [])
    with pymupdf.open(tmp_path / "copy.pdf") as doc:
        assert redact._pictures(doc[0]) == []
        pix = doc[0].get_pixmap(dpi=36)
        middle = pix.pixel(int((logo.x0 + logo.x1) / 2 / 2), int((logo.y0 + logo.y1) / 2 / 2))
        assert middle[:3] == (0, 0, 0)
    plain = redact_pdf(tmp_path / "w2.pdf", tmp_path / "plain.pdf", NAME)
    assert plain["pictures_blacked_out"] is False
    with pymupdf.open(tmp_path / "plain.pdf") as doc:
        pix = doc[0].get_pixmap(dpi=36)
        assert pix.pixel(int((logo.x0 + logo.x1) / 4), int((logo.y0 + logo.y1) / 4))[:3] != (0, 0, 0)


def test_a_string_no_page_uses_is_said_elsewhere_and_a_tag_without_a_page_too():
    doc = pymupdf.open()
    doc.new_page()
    loose = doc.get_new_xref()
    doc.update_object(loose, "<< /Alt (Jordan Sample) >>")          # no page reaches it
    parent = doc.get_new_xref()
    doc.update_object(parent, f"<< /Pg {doc[0].xref} 0 R >>")
    child = doc.get_new_xref()
    doc.update_object(child, f"<< /P {parent} 0 R /Alt (Riley Example) >>")   # its parent's page
    assert redact.found_in(doc, Rules(["Jordan Sample", "Riley Example"], [])) == [
        {"text": "Jordan Sample", "pages": [], "elsewhere": True},
        {"text": "Riley Example", "pages": [1], "elsewhere": False}]


def test_a_tag_whose_parents_go_round_in_a_circle_is_said_elsewhere():
    doc = pymupdf.open()
    doc.new_page()
    a, b = doc.get_new_xref(), doc.get_new_xref()
    doc.update_object(a, f"<< /P {b} 0 R /Alt (Jordan Sample) >>")
    doc.update_object(b, f"<< /P {a} 0 R >>")
    assert redact.found_in(doc, Rules(["Jordan Sample"], [])) == [
        {"text": "Jordan Sample", "pages": [], "elsewhere": True}]


def test_a_number_that_places_what_is_drawn_is_not_text_left_in_the_structure():
    """2026-11-04: a 4-digit literal was found as the decimals of `301.12347 TD` on 30 pages of a
    copy no page of which showed it. Only a PDF's strings, `(...)` and `<hex>`, are looked in."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((40, 60), "Nothing here", fontsize=9)
    xref = page.get_contents()[0]
    doc.update_stream(xref, doc.xref_stream(xref) + b"\nq 1 0 0 1 301.12347 512.4567 cm 1234 0 m Q\n")
    assert redact.found_in(doc, Rules(["1234", "4567"], [])) == []
    doc.update_stream(xref, doc.xref_stream(xref) + b"\nBT (No. 1234) Tj <0034003500360037> Tj ET\n")
    assert [(x["text"], x["pages"]) for x in redact.found_in(doc, Rules(["1234", "4567"], []))] == [
        ("1234", [1]), ("4567", [1])]


def test_strings_of_decodes_escapes_brackets_and_hex():
    got = redact.strings_of(b"301.5 Td (Jordan \\(S\\) \\101b\\n\\\nx) Tj <FEFF004A> <<\n/Alt (a(b)c) >> <4>")
    assert got == b"jordan (s) ab\nx\x00a(b)c\x00\xfe\xff\x00j\x00@"
