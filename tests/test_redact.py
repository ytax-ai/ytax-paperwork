# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Redaction of a working folder's originals into its redacted/ — synthetic documents only."""
from __future__ import annotations

import hashlib
import json
import shutil

import pymupdf
import pytest

from ytax_paperwork import redact
from ytax_paperwork.redact import (STAGES, Rules, parse_rules, redact_folder, redact_scan, redact_text,
                                safe_stem)
from ytax_paperwork.suggest import covered, suggest, variants

LINES = [
    (40, 60, "a Employee's social security number"),
    (40, 74, "900-11-2222"),
    (40, 100, "e/f Employee's name, address, and ZIP code"),
    (40, 114, "Casey Example"),
    (40, 128, "12 Sample Road, Anytown, NY 10001"),
    (320, 60, "1 Wages, tips, other comp."),
    (320, 74, "51,200.00"),
    (320, 100, "2 Federal income tax withheld"),
    (320, 114, "4,100.00"),
]


def make_pdf(path, lines=LINES):
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    for x, y, text in lines:
        page.insert_text((x, y), text, fontsize=9)
    doc.save(path)
    doc.close()


def text_of(path):
    with pymupdf.open(path) as doc:
        return "\n".join(page.get_text("text") for page in doc)


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "Casey Example W-2.pdf")
    return tmp_path


def test_the_copy_hides_the_rules_and_keeps_the_figures(folder):
    rules = Rules(["Casey Example", "12 Sample Road, Anytown, NY 10001"],
                  [r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)"])
    report = redact_folder(folder, rules)
    [done] = report["files"]
    assert done["status"] == "written", done
    assert done["output"] == "REDACTED W-2.pdf"            # the name carried the person's name
    text = text_of(folder / "redacted" / done["output"])
    for gone in ("Casey", "900-11-2222", "Sample Road"):
        assert gone not in text
    for kept in ("51,200.00", "4,100.00", "Wages, tips"):
        assert kept in text
    # the original is untouched, and the report sits beside redacted/, never in it
    assert "Casey Example" in text_of(folder / "originals" / "Casey Example W-2.pdf")
    record = json.loads((folder / redact.REPORT_NAME).read_text())["files"][0]
    assert record["output"] == done["output"]
    # a reader of the copies pairs each with its original through these (the transcription contract)
    original = folder / "originals" / "Casey Example W-2.pdf"
    assert record["original_sha256"] == hashlib.sha256(original.read_bytes()).hexdigest()
    assert record["sha256"] == hashlib.sha256((folder / "redacted" / done["output"]).read_bytes()).hexdigest()
    assert sorted(p.name for p in (folder / "redacted").iterdir()) == [done["output"]]


def test_a_rerun_replaces_its_own_copy_but_never_a_persons_file(folder):
    rules = Rules(["Casey Example"], [])
    first = redact_folder(folder, rules)["files"][0]
    again = redact_folder(folder, Rules(["Casey Example", "900-11-2222"], []))["files"][0]
    assert again["status"] == "written" and again["redactions"] > first["redactions"]
    (folder / "redacted" / again["output"]).write_bytes(b"%PDF-1.4 the person's own file")
    refused = redact_folder(folder, rules)["files"][0]
    assert refused["status"] == "not written"
    assert "did not write" in refused["reason"]
    assert (folder / "redacted" / again["output"]).read_bytes().startswith(b"%PDF-1.4 the person's")


def test_an_identifier_printed_under_a_figure_never_takes_part_of_it(tmp_path):
    # measured on the synthetic corpus: a long address line running under a W-2's box 1 took the
    # figure's first digit, and the copy read 1,770.30 for 41,770.30
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "w2.pdf", [
        (40, 60, "c Employer's name, address, and ZIP code"),
        (40, 74, "Payroll Office, 1 Long Street Name Here, Anytown, NY 10001-1104"),
        (296, 70, "41,770.30"),
    ])
    done = redact_folder(tmp_path, Rules(["Payroll Office, 1 Long Street Name Here, Anytown, NY 10001-1104"], []))
    [f] = done["files"]
    assert f["status"] == "written" and f["partly_hidden_pages"] == [1]
    # the string only partly hidden is named, for the person to look at that place
    assert f["partly_hidden"] == [{"page": 1, "texts": ["Payroll Office, 1 Long Street Name Here, Anytown, NY 10001-1104"]}]
    text = text_of(tmp_path / "redacted" / f["output"])
    assert "41,770.30" in text and "Payroll Office" not in text and "Anytown" not in text   # whole


def test_an_identifier_printed_over_a_figure_on_its_own_line_is_hidden_whole(tmp_path):
    # seen on a worksheet: an SSN set over a year's last three digits; cutting the box back at the
    # figure left the SSN's last four printed
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "worksheet.pdf", [(340, 60, "024"), (345, 60, "900-28-0013")])
    [f] = redact_folder(tmp_path, Rules(["900-28-0013"], []))["files"]
    words = text_of(tmp_path / "redacted" / f["output"])
    assert not any(d in words for d in ("0013", "-28-", "900"))
    assert f["figures_taken"] == [{"page": 1, "texts": ["900-28-0013"]}]


def test_a_file_no_rule_matches_is_copied_over_unchanged(folder):
    done = redact_folder(folder, Rules(["Nobody Here"], []))["files"][0]
    assert done["status"] == "copied" and "no rule matched" in done["reason"]
    original = folder / "originals" / "Casey Example W-2.pdf"
    assert (folder / "redacted" / done["output"]).read_bytes() == original.read_bytes()
    again = redact_folder(folder, Rules(["Nobody Here"], []))["files"][0]     # a rerun replaces it
    assert again["status"] == "copied" and again["output"] == done["output"]


def test_a_file_a_rule_still_matches_in_is_never_copied_over(folder, monkeypatch):
    def still(src, dest, rules):
        raise redact.Unhidden("a rule still matches after redaction")
    monkeypatch.setattr(redact, "redact_pdf", still)
    done = redact_folder(folder, Rules(["Casey Example"], []))["files"][0]
    assert done["status"] == "not written" and not any((folder / "redacted").iterdir())


def test_rules_need_configured_and_refuse_an_empty_match():
    with pytest.raises(ValueError):
        parse_rules({"configured": False, "literals": ["x y"]})
    with pytest.raises(ValueError):
        parse_rules({"configured": True, "literals": [], "patterns": ["a*"]})
    assert parse_rules({"configured": True, "literals": [" Casey Example "]}).literals == ["Casey Example"]


def test_markdown_text_and_names_are_redacted_alike():
    rules = Rules(["Casey Example"], [r"\d{3}-\d{2}-\d{4}"])
    text, n = redact_text("| e/f Employee's name<br>CASEY EXAMPLE | a SSN<br>900-11-2222 |", rules)
    assert (text, n) == ("| e/f Employee's name<br>REDACTED | a SSN<br>REDACTED |", 2)
    assert safe_stem("w2_casey_example_900-11-2222", rules) == "w2_REDACTED_REDACTED"


def test_suggestions_are_the_identifiers_and_never_an_amount(folder):
    found = {s.value: s for s in suggest([folder / "originals" / "Casey Example W-2.pdf"], ocr="never")}
    assert set(found) == {"900-11-2222", "Casey Example", "12 Sample Road, Anytown, NY 10001"}
    assert found["Casey Example"].whose == "yours"
    assert found["900-11-2222"].kind == "ID number"
    assert found["900-11-2222"].variants == ["900112222", "XXX-XX-2222", "***-**-2222"]
    assert found["12 Sample Road, Anytown, NY 10001"].variants == ["12 Sample Road"]


def test_variants():
    assert variants("Casey Example", "name or address") == ["Example, Casey", "Example Casey"]
    assert variants("Harbor Savings Bank", "name or address") == []
    assert variants("00-1234567", "ID number") == ["001234567"]


def _scan_copy_text(path):
    from ytax_paperwork.words import read_pages
    with pymupdf.open(path) as doc:
        assert not any(page.get_text("text").strip() for page in doc)      # pictures only
        assert not any(doc.metadata.get(k) for k in ("title", "author", "creator", "producer"))
    return " ".join(w.text for page in read_pages(path) for w in page.words)


def test_a_photo_becomes_a_redacted_picture_pdf(tmp_path):
    # a scan or photo has no text layer to remove: its copy is a PDF of the picture with every
    # match painted out, found where ytax-paperwork's OCR reads it (OCR runs here; a few seconds)
    pytest.importorskip("rapidocr")
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "w2.pdf")
    with pymupdf.open(tmp_path / "w2.pdf") as doc:
        doc[0].get_pixmap(dpi=200).save(tmp_path / "originals" / "Casey Example W-2.png")
    found = suggest([tmp_path / "originals" / "Casey Example W-2.png"])
    assert {"900-11-2222", "Casey Example"} <= {s.value for s in found}
    rules = Rules([s.value for s in found] + [v for s in found for v in s.variants], [])
    [done] = redact_folder(tmp_path, rules)["files"]
    assert (done["status"], done["kind"], done["output"]) == ("written", "scan", "REDACTED W-2.pdf")
    text = _scan_copy_text(tmp_path / "redacted" / done["output"])
    assert "casey" not in text.lower() and "900-11-2222" not in text
    assert "51,200.00" in text and "Wages" in text


def test_a_scanned_pdf_is_painted_out_where_a_literal_reads_with_other_spacing(tmp_path):
    # the literal is typed with one space; on the page it is the same words, in another case
    pytest.importorskip("rapidocr")
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "w2.pdf")
    scan = pymupdf.open()
    with pymupdf.open(tmp_path / "w2.pdf") as doc:
        pix = doc[0].get_pixmap(dpi=200)
        page = scan.new_page(width=doc[0].rect.width, height=doc[0].rect.height)
        page.insert_image(page.rect, pixmap=pix)
    scan.save(tmp_path / "originals" / "w2 scan.pdf")
    rules = Rules(["casey   example"], [r"\d{3}-\d{2}-\d{4}"])
    [done] = redact_folder(tmp_path, rules)["files"]
    assert (done["status"], done["kind"], done["output"]) == ("written", "scan", "w2 scan.pdf")
    text = _scan_copy_text(tmp_path / "redacted" / "w2 scan.pdf")
    assert "casey" not in text.lower() and "900-11-2222" not in text and "4,100.00" in text


def test_covered_means_the_whole_value_is_hidden():
    import re
    full = "12 Sample Road, Anytown, NY 10001"
    assert not covered(full, ["12 Sample Road"], [])         # the city and ZIP would stay printed
    assert covered(full, [full.upper()], [])
    assert covered("900-11-2222", [], [re.compile(r"\d{3}-\d{2}-\d{4}")])
    assert not covered("SSN 900-11-2222", [], [re.compile(r"\d{3}-\d{2}-\d{4}")])


def test_a_subfolder_is_kept_and_its_name_hidden_as_a_files_is(tmp_path):
    (tmp_path / "originals" / "Casey Example" / "1099").mkdir(parents=True)
    (tmp_path / "originals" / ".trash").mkdir()
    make_pdf(tmp_path / "originals" / "Casey Example" / "1099" / "W-2.pdf")
    make_pdf(tmp_path / "originals" / ".trash" / "old.pdf")
    rules = Rules(["Casey Example", "12 Sample Road, Anytown, NY 10001"],
                  [r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)"])
    [done] = redact_folder(tmp_path, rules)["files"]
    assert (done["original"], done["status"], done["output"]) == (
        "Casey Example/1099/W-2.pdf", "written", "REDACTED/1099/W-2.pdf")
    assert "Casey" not in text_of(tmp_path / "redacted" / "REDACTED" / "1099" / "W-2.pdf")
    # a second run replaces its own copy in the subfolder
    [again] = redact_folder(tmp_path, rules)["files"]
    assert again["status"] == "written", again


def test_a_forms_printed_instructions_suggest_nothing(tmp_path):
    """Seen 2026-10-22: a statement's back page of instructions gave thousands of suggestions —
    a sentence naming "the name, SSN, date of birth" read as a caption, and the paragraph under it
    as values. Made-up text in the same shape; the filled-in caption above still finds its value."""
    lines = [
        (72, 72, "RECIPIENT'S name"),
        (72, 86, "Casey Example"),
        (72, 160, "Part I. Lists each covered individual. For each line, the report"),
        (72, 174, "includes the name, SSN, date of birth, and the months of coverage"),
        (72, 188, "for each covered individual. If you certified that one or more of"),
        (72, 202, "the individuals is not in your tax family, they will not be listed"),
        (72, 216, "more months."),
        (72, 260, "Account number (see instructions)"),
        (72, 274, "Form 1095-A (2025)"),
        (72, 300, "Call 800-555-0100 with questions."),
    ]
    make_pdf(tmp_path / "statement.pdf", lines)
    found = [s.value for s in suggest([tmp_path / "statement.pdf"], ocr="never")]
    assert found == ["Casey Example"]


def test_a_number_caption_suggests_only_a_number(tmp_path):
    """Seen 2026-10-22: a K-1 statement's "Social Security number" header column held the
    statement's lines ("8. Net short-term capital gain (loss) ~~~ 8."), and each was suggested.
    Under a number's caption only a number is; a line with leaders ends the column."""
    lines = [
        (72, 72, "Social Security number"),
        (72, 86, "8. Net short-term capital gain (loss) ~~~~~~~~~~~~ 8."),
        (72, 100, "9a. Net long-term capital gain (loss) ~~~~~~~~~~~~ 9a."),
        (300, 72, "Partner's identifying number"),
        (300, 86, "XXX-XX-4321"),
        (300, 120, "E-mail"),
        (300, 134, "Contact the partnership"),
    ]
    make_pdf(tmp_path / "statement.pdf", lines)
    found = [s.value for s in suggest([tmp_path / "statement.pdf"], ocr="never")]
    assert found == ["XXX-XX-4321"]


def test_a_box_caption_and_an_envelope_notice_are_not_a_persons(tmp_path):
    """Seen 2026-10-22: "Box 3: Other Income" under "Recipient Name:", and an envelope's
    "IMPORTANT TAX INFORMATION ENCLOSED" under the payer's caption, were suggested."""
    lines = [
        (72, 72, "Recipient Name:"),
        (72, 86, "Box 3: Other Income"),
        (300, 72, "PAYER'S name and address"),
        (300, 86, "IMPORTANT TAX INFORMATION ENCLOSED"),
        (300, 100, "Sample Savings Bank"),
    ]
    make_pdf(tmp_path / "statement.pdf", lines)
    found = [s.value for s in suggest([tmp_path / "statement.pdf"], ocr="never")]
    assert "Box 3: Other Income" not in found
    assert "IMPORTANT TAX INFORMATION ENCLOSED" not in found


def _picture(kind):
    import io
    import math
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (900, 150), "white")
    draw = ImageDraw.Draw(image)
    if kind == "logo":
        draw.ellipse((10, 10, 130, 130), fill="navy")
        draw.rectangle((160, 40, 880, 110), fill="orange")
    elif kind == "signature":
        draw.line([(30 + i * 8, 75 + 40 * math.sin(i / 2.3) + 15 * math.sin(i * 1.7)) for i in range(100)],
                  fill="black", width=5)
    else:
        draw.text((20, 40), kind, fill="black", font=ImageFont.load_default(size=56))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def _pdf_with_pictures(path, kinds):
    make_pdf(path)
    with pymupdf.open(path) as doc:
        for i, kind in enumerate(kinds):
            doc[0].insert_image(pymupdf.Rect(40, 300 + 80 * i, 340, 350 + 80 * i), stream=_picture(kind))
        doc.saveIncr()


def test_a_pdfs_pictures_are_painted_where_a_rule_matches_and_taken_out_where_ocr_reads_nothing(tmp_path):
    # OCR runs here; a few seconds
    pytest.importorskip("rapidocr")
    from ytax_paperwork.redact import _picture_words, _pictures
    (tmp_path / "originals").mkdir()
    _pdf_with_pictures(tmp_path / "originals" / "w2.pdf", ["logo", "Casey Example", "Form W-2 Wage Statement",
                                                           "signature"])
    [done] = redact_folder(tmp_path, Rules(["Casey Example"], [r"\d{3}-\d{2}-\d{4}"]))["files"]
    assert done["status"] == "written"
    assert (done["picture_pages"], done["pictures_taken_out_pages"]) == ([1], [1])
    with pymupdf.open(tmp_path / "redacted" / "w2.pdf") as doc:
        left = [" ".join(w.text for w in _picture_words(doc[0], b)) for b in _pictures(doc[0])]
        assert "51,200.00" in doc[0].get_text("text")
    # the logo and the signature are gone; the name is painted out; the form's words are kept
    assert len(left) == 2 and "casey" not in " ".join(left).lower() and "Wage" in left[1]


def test_without_ocr_every_picture_is_taken_out(tmp_path, monkeypatch):
    from ytax_paperwork import words
    from ytax_paperwork.redact import _pictures

    def no_ocr():
        raise words.OcrUnavailable("not installed here")
    monkeypatch.setattr(words, "_engine", no_ocr)
    (tmp_path / "originals").mkdir()
    _pdf_with_pictures(tmp_path / "originals" / "w2.pdf", ["Casey Example", "logo"])
    [done] = redact_folder(tmp_path, Rules(["Casey Example"], []))["files"]
    assert (done["status"], done["picture_pages"], done["pictures_taken_out_pages"]) == ("written", [], [1])
    with pymupdf.open(tmp_path / "redacted" / "w2.pdf") as doc:
        assert _pictures(doc[0]) == [] and "51,200.00" in doc[0].get_text("text")


def test_a_kept_string_is_left_printed_though_a_label_or_a_pattern_finds_it(folder):
    """`keep` (2026-10-28): strings the person unticked in Find more to hide. A whole value in any
    letter case; the rest of what the rules find is hidden as before."""
    rules = parse_rules({"configured": True, "labels": ["Name", "Address"],
                         "patterns": [r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)"], "keep": ["casey example", "900-11-2222"]})
    assert rules.keep == ["casey example", "900-11-2222"]
    report = redact_folder(folder, rules)
    [done] = report["files"]
    assert done["status"] == "written", done                  # left printed is not "a value left in"
    text = text_of(folder / "redacted" / done["output"])
    assert "Casey Example" in text and "900-11-2222" in text
    assert "Sample Road" not in text                          # the Address label still hides its value
    # the same in a transcription and a file name: whole values only
    assert redact_text("SSN 900-11-2222 and 900-11-3333", rules) == ("SSN 900-11-2222 and REDACTED", 1)
    assert safe_stem("w2_900-11-2222_900-11-3333", rules) == "w2_900-11-2222_REDACTED"


def test_a_string_both_hidden_and_kept_is_refused():
    with pytest.raises(ValueError, match="both in literals and in keep"):
        parse_rules({"configured": True, "literals": ["Casey Example"], "keep": ["CASEY EXAMPLE"]})
    with pytest.raises(ValueError, match="keep must be"):
        parse_rules({"configured": True, "literals": ["x y"], "keep": [""]})


def _two_pages(path):
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page(width=612, height=792)
        for x, y, text in LINES:
            page.insert_text((x, y), text, fontsize=9)
    doc.save(path)
    doc.close()


def test_each_file_says_its_stage_and_page_as_it_is_redacted(tmp_path):
    """2026-11-04: one long return took minutes with the bar at "1 of 1" the whole time. Within a
    file each stage is said, with the page it is on: the page's bar moves, and says where it is."""
    (tmp_path / "originals").mkdir()
    _two_pages(tmp_path / "originals" / "w2.pdf")
    said = []
    [done] = redact_folder(tmp_path, Rules(["Casey Example"], [], labels=["Name"]),
                           on_part=lambda *a: said.append(a))["files"]
    assert done["status"] == "written" and done["in_structure"] == []
    assert said == [("reading its pages", 0, 0),
                    ("finding what to hide", 0, 2), ("finding what to hide", 1, 2),
                    ("hiding", 0, 2), ("hiding", 1, 2), ("saving the copy", 0, 0),
                    ("checking the copy", 0, 2), ("checking the copy", 1, 2)]
    assert list(dict.fromkeys(s for s, *_ in said)) == list(STAGES)


def test_without_labels_a_file_is_not_read_first_and_no_one_need_listen(tmp_path):
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "w2.pdf")
    said = []
    redact_folder(tmp_path, Rules(["Casey Example"], []), on_part=lambda *a: said.append(a))
    assert said[0] == ("finding what to hide", 0, 1) and said[-1] == ("checking the copy", 0, 1)
    shutil.rmtree(tmp_path / "redacted")
    assert redact_folder(tmp_path, Rules(["Casey Example"], []))["files"][0]["status"] == "written"


def test_a_scan_says_its_stages_too(tmp_path):
    pytest.importorskip("rapidocr")
    make_pdf(tmp_path / "w2.pdf")
    scan = pymupdf.open()
    with pymupdf.open(tmp_path / "w2.pdf") as doc:
        pix = doc[0].get_pixmap(dpi=200)
        page = scan.new_page(width=doc[0].rect.width, height=doc[0].rect.height)
        page.insert_image(page.rect, pixmap=pix)
    scan.save(tmp_path / "scan.pdf")
    said = []
    redact_scan(tmp_path / "scan.pdf", tmp_path / "copy.pdf", Rules(["Casey Example"], []),
                on_part=lambda *a: said.append(a))
    assert said == [("reading its pages", 0, 0), ("finding what to hide", 0, 1), ("hiding", 0, 1),
                    ("saving the copy", 0, 0), ("checking the copy", 0, 0)]


def test_only_the_chosen_originals_are_written_again(tmp_path):
    """2026-11-04: after a run, the originals ticked in the table are written again; the others'
    copies and records are left as they are, and the report keeps the originals' order."""
    (tmp_path / "originals").mkdir()
    for name in ("a W-2.pdf", "b W-2.pdf", "c W-2.pdf"):
        make_pdf(tmp_path / "originals" / name)
    (tmp_path / "originals" / "d broken.pdf").write_bytes(b"%PDF-1.7 not a pdf")
    first = redact_folder(tmp_path, Rules(["Casey Example"], []))["files"]
    assert [f["status"] for f in first] == ["written", "written", "written", "not written"]
    kept = (tmp_path / "redacted" / "a W-2.pdf").read_bytes()
    said = []
    again = redact_folder(tmp_path, Rules(["Casey Example", "900-11-2222"], []),
                          on_file=lambda *a: said.append(a), only=["b W-2.pdf"])["files"]
    assert said == [(0, 1, "b W-2.pdf")]
    assert [f["original"] for f in again] == ["a W-2.pdf", "b W-2.pdf", "c W-2.pdf", "d broken.pdf"]
    assert [f["status"] for f in again] == ["written", "written", "written", "not written"]
    assert (tmp_path / "redacted" / "a W-2.pdf").read_bytes() == kept
    assert "900-11-2222" not in text_of(tmp_path / "redacted" / "b W-2.pdf")
    assert "900-11-2222" in text_of(tmp_path / "redacted" / "c W-2.pdf")
    assert json.loads((tmp_path / redact.REPORT_NAME).read_text())["files"] == again


def test_two_originals_that_hide_alike_keep_their_names_when_one_is_written_again(tmp_path):
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "Casey Example W-2.pdf")
    make_pdf(tmp_path / "originals" / "CASEY EXAMPLE W-2.pdf")
    first = {f["original"]: f["output"] for f in redact_folder(tmp_path, Rules(["Casey Example"], []))["files"]}
    for name in first:
        again = {f["original"]: f["output"] for f in redact_folder(tmp_path, Rules(["Casey Example"], []),
                                                                     only=[name])["files"]}
        assert again == first
    assert sorted(p.name for p in (tmp_path / "redacted").iterdir()) == sorted(first.values())


def test_a_stop_is_taken_at_the_next_page_and_that_copy_is_not_written(tmp_path):
    """2026-11-04: Stop did nothing for minutes on a 750-page return: it was taken only between
    files. It is taken at the next page now; that file's copy is not written, no half-made file
    is left, and the copies written before it are kept and recorded."""
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "a.pdf")
    _two_pages(tmp_path / "originals" / "b.pdf")
    calls = []

    def stop_on_b(stage, done, of):
        calls.append((stage, done))
        if (stage, done) == ("checking the copy", 1) and len(calls) > 8:
            raise redact.Stopped
    with pytest.raises(redact.Stopped):
        redact_folder(tmp_path, Rules(["Casey Example"], []), on_part=stop_on_b)
    assert sorted(p.name for p in (tmp_path / "redacted").iterdir()) == ["a.pdf"]
    files = json.loads((tmp_path / redact.REPORT_NAME).read_text())["files"]
    assert [(f["original"], f["status"], f.get("reason")) for f in files] == [
        ("a.pdf", "written", None), ("b.pdf", "not written", "stopped before its copy was finished")]


def test_a_date_of_birth_one_part_to_a_box_is_found_and_hidden_in_every_form(tmp_path):
    """The label finds it in a made-up layout like the return's, and the redaction hides the boxed
    date and the same date written elsewhere as eight digits."""
    lines = [(180, 90, "04"), (202, 90, "12"), (224, 90, "1980"), (176, 100, "Your Date of Birth (MM/DD/YYYY)"),
             (300, 200, "Your date of birth (mmddyyyy)"), (300, 214, "04121980"),
             (40, 300, "1 Wages, tips, other comp."), (40, 314, "51,200.00")]
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "return.pdf", lines)
    [done] = redact_folder(tmp_path, Rules([], [], ["Date of birth"]))["files"]
    assert done["status"] == "written", done
    text = text_of(tmp_path / "redacted" / done["output"])
    assert "1980" not in text and "04121980" not in text and "51,200.00" in text
