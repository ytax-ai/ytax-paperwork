# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""A rule's text is found however the page prints it: a soft hyphen or a zero-width character
inside a name, a name split with a hyphen over two lines in two text blocks, a ligature (`ﬁ`) on
the page or in the rule, a compatibility form (a full-width letter, a decomposed accent), a dash
that is not `-`, and any letter case. Each test checks the copy's own text: the name's pieces are
gone, not only covered, and what stands beside them stays. Every name here is made up."""
from __future__ import annotations

import pymupdf
import pytest

from ytax_paperwork import redact
from ytax_paperwork.library import PATTERNS
from ytax_paperwork.redact import Rules, find_terms, match_boxes, redact_folder, redact_text, safe_stem
from ytax_paperwork.words import Word

from test_redact import make_pdf, text_of

PATTERN = {p["id"]: p["regex"] for p in PATTERNS}

# A Helvetica whose byte codes below 32 draw these glyphs: what a PDF from a word processor or a
# typesetter can hold, and the base-14 fonts `insert_text` uses cannot draw.
GLYPHS = {1: "fi", 2: "fl", 3: "ffi", 4: "sfthyphen", 5: "uni200B", 6: "uni200C", 7: "uni200D",
          8: "uni2060", 11: "uniFEFF", 12: "uni00A0", 14: "uni2010", 15: "uni2011", 16: "uniFF2A",
          17: "uni0301", 18: "uni2013", 19: "uni00AD"}
FI, FL, FFI, SOFT, ZWSP, ZWNJ, ZWJ, WJ, BOM, NBSP, HYPHEN, NBHYPHEN, FULL_J, ACUTE, EN_DASH = (
    "\x01", "\x02", "\x03", "\x04", "\x05", "\x06", "\x07", "\x08", "\x0b", "\x0c", "\x0e", "\x0f",
    "\x10", "\x11", "\x12")


def special_pdf(path, lines):
    """A one-page PDF of `lines` (x, y, text) in the font of `GLYPHS`: a byte below 32 in a text
    draws its glyph there."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    font = doc.get_new_xref()
    diffs = " ".join(f"{code} /{name}" for code, name in GLYPHS.items())
    doc.update_object(font, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding << /Type /Encoding "
                            f"/BaseEncoding /WinAnsiEncoding /Differences [ {diffs} ] >> >>")
    doc.xref_set_key(page.xref, "Resources", f"<< /Font << /FX {font} 0 R >> >>")
    ops = []
    for x, y, text in lines:
        raw = "".join(f"\\{ord(c):03o}" if ord(c) < 32 or ord(c) > 126 or c in "()\\" else c for c in text)
        ops.append(f"BT /FX 9 Tf {x} {792 - y} Td ({raw}) Tj ET")
    contents = doc.get_new_xref()
    doc.update_object(contents, "<<>>")
    doc.update_stream(contents, "\n".join(ops).encode("latin-1"))
    doc.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
    doc.save(path)
    doc.close()


def statement(name_lines):
    """A made-up statement: the name's lines under their caption, a figure beside them."""
    return [(40, 100, "RECIPIENT'S name"), *name_lines, (320, 100, "1 Interest income"), (320, 114, "321.09")]


def copy_of(tmp_path, lines, rules, make=special_pdf):
    (tmp_path / "originals").mkdir(exist_ok=True)
    make(tmp_path / "originals" / "statement.pdf", lines)
    [done] = redact_folder(tmp_path, rules)["files"]
    assert done["status"] == "written", done
    assert not done["still_matching"], done
    return text_of(tmp_path / "redacted" / done["output"])


def assert_gone(text, *pieces):
    """Every piece of the name is gone from the copy's text, the caption and the figure stay."""
    read = text.casefold()
    for piece in pieces:
        assert piece.casefold() not in read, (piece, text)
    assert "RECIPIENT'S name" in text and "321.09" in text and "Interest income" in text, text


# --- the three shapes of the issue ---------------------------------------------------------------

@pytest.mark.parametrize("make, soft", [(make_pdf, "\xad"), (special_pdf, SOFT), (special_pdf, "\x13")],
                         ids=["winansi-prints-a-hyphen", "sfthyphen", "uni00AD"])
def test_a_soft_hyphen_inside_a_name_is_hidden(tmp_path, make, soft):
    text = copy_of(tmp_path, statement([(40, 114, f"Jor{soft}dan Sample")]), Rules(["Jordan Sample"], []), make)
    assert_gone(text, "Jor", "dan", "Sample")


@pytest.mark.parametrize("make, dash", [(make_pdf, "-"), (make_pdf, "\xad"), (special_pdf, SOFT),
                                        (special_pdf, HYPHEN)], ids=["hyphen", "winansi-soft", "soft", "u2010"])
def test_a_name_split_with_a_hyphen_over_two_text_blocks_is_hidden(tmp_path, make, dash):
    # each line drawn on its own is a text block of its own: the search joins a block's lines only
    text = copy_of(tmp_path, statement([(40, 114, f"Casey Exam{dash}"), (40, 128, "ple")]),
                   Rules(["Casey Example"], []), make)
    assert_gone(text, "Casey", "Exam", "ple")
    assert "-" not in text.replace("RECIPIENT'S", "")          # the hyphen's glyph went with it


def test_a_name_over_two_text_blocks_without_a_hyphen_is_hidden(tmp_path):
    text = copy_of(tmp_path, statement([(40, 114, "Casey"), (40, 128, "Example")]), Rules(["Casey Example"], []),
                   make_pdf)
    assert_gone(text, "Casey", "Example")


@pytest.mark.parametrize("printed, rule", [
    (f"Riley Gri{FFI}n", "Riley Griffin"),            # a ligature on the page, letters in the rule
    ("Riley Griffin", "Riley Griﬃn"),            # letters on the page, a ligature in the rule
    (f"Riley Gri{FFI}n", "Riley Griﬃn"),         # a ligature in both
    (f"Casey Du{FL}o", "Casey Duflo"),
    (f"Casey Du{FL}o", "Casey Duﬂo"),
    (f"Jordan {FI}nch", "Jordan Finch"),
])
def test_a_ligature_is_found_either_way_and_its_glyph_removed(tmp_path, printed, rule):
    text = copy_of(tmp_path, statement([(40, 114, printed)]), Rules([rule], []))
    assert_gone(text, "Riley", "Gri", "ﬃ", "Casey", "Du", "ﬂ", "ﬁ", "nch", "Jordan")


def test_the_check_after_saving_sees_a_ligature_a_soft_hyphen_and_a_split(tmp_path):
    # the check reads the page as the search does: what is left is named, never passed over
    special_pdf(tmp_path / "page.pdf", statement([(40, 114, f"Riley Gri{FFI}n"), (40, 140, f"Jor{SOFT}dan Sample"),
                                                  (40, 160, "Casey Exam-"), (40, 174, "ple")]))
    rules = Rules(["Riley Griffin", "Jordan Sample", "Casey Example"], [])
    with pymupdf.open(tmp_path / "page.pdf") as doc:
        left = {x["text"] for x in rules.left_on(doc[0])}
        assert left == {"Riley Griffin", "Jordan Sample", "Casey Example"}
        assert rules.occur_on(doc[0])


# --- the same class: what prints nothing, compatibility forms, dashes, letter case ---------------

@pytest.mark.parametrize("mark", [ZWSP, ZWNJ, ZWJ, WJ, BOM], ids=["zwsp", "zwnj", "zwj", "word-joiner", "bom"])
def test_a_zero_width_character_inside_a_name_is_hidden(tmp_path, mark):
    text = copy_of(tmp_path, statement([(40, 114, f"Jor{mark}dan Sam{mark}ple")]), Rules(["Jordan Sample"], []))
    assert_gone(text, "Jor", "dan", "Sam", "ple")


def test_a_no_break_space_inside_a_name_is_hidden(tmp_path):
    text = copy_of(tmp_path, statement([(40, 114, f"Jordan{NBSP}Sample")]), Rules(["Jordan Sample"], []))
    assert_gone(text, "Jordan", "Sample")


@pytest.mark.parametrize("printed, rule", [
    (f"{FULL_J}ordan Sample", "Jordan Sample"),              # a full-width letter on the page
    ("Jordan Sample", "Ｊordan Sample"),                 # in the rule
    (f"Jose{ACUTE} Sample", "José Sample"),             # an accent decomposed on the page
    ("José Sample", "José Sample"),                # in the rule
], ids=["full-width-page", "full-width-rule", "decomposed-page", "decomposed-rule"])
def test_a_compatibility_form_is_found_either_way(tmp_path, printed, rule):
    text = copy_of(tmp_path, statement([(40, 114, printed)]), Rules([rule], []))
    assert_gone(text, "ordan", "Jos", "Sample")


@pytest.mark.parametrize("printed, rule", [
    ("Jordan Groß", "JORDAN GROSS"), ("JORDAN GROSS", "Jordan Groß"), ("jordan groß", "Jordan Groß"),
    ("JOSÉ SAMPLE", "josé sample"), ("josé sample", "JOSÉ SAMPLE"), ("JoSÉ SaMpLe", "José Sample"),
])
def test_any_letter_case_is_found(tmp_path, printed, rule):
    text = copy_of(tmp_path, statement([(40, 114, printed)]), Rules([rule], []), make_pdf)
    assert_gone(text, "Jordan", "Gro", "Jos", "Sample")


@pytest.mark.parametrize("dash", [HYPHEN, NBHYPHEN, EN_DASH], ids=["u2010", "u2011", "u2013"])
def test_a_name_with_another_dash_is_found(tmp_path, dash):
    text = copy_of(tmp_path, statement([(40, 114, f"Avery Smith{dash}Jones")]), Rules(["Avery Smith-Jones"], []))
    assert_gone(text, "Avery", "Smith", "Jones")


@pytest.mark.parametrize("printed", [f"900{NBHYPHEN}11{NBHYPHEN}2222", f"900{HYPHEN}11{HYPHEN}2222",
                                     f"900-11-{ZWSP}2222", f"900{SOFT}-11-2222"],
                         ids=["u2011", "u2010", "zwsp", "soft"])
def test_a_pattern_matches_an_ssn_printed_with_other_dashes_or_marks(tmp_path, printed):
    lines = statement([(40, 114, "Jordan Sample"), (40, 140, "RECIPIENT'S TIN"), (40, 154, printed)])
    text = copy_of(tmp_path, lines, Rules(["Jordan Sample"], [PATTERN["ssn"]]))
    assert_gone(text, "900", "2222", "Jordan")


def test_a_caption_printed_with_a_ligature_still_names_its_label(tmp_path):
    lines = [(40, 100, f"RECIPIENT'S identi{FI}cation number"), (40, 114, "900-28-0013"),
             (40, 140, "RECIPIENT'S name"), (320, 100, "1 Interest income"), (320, 114, "321.09")]
    text = copy_of(tmp_path, lines, Rules([], [], ["Identification number"]))
    assert "900-28-0013" not in text and "0013" not in text, text
    assert "321.09" in text


def test_a_name_inside_a_longer_word_through_a_mark_is_still_judged_where_it_stands(tmp_path):
    # the over-redaction rules hold on the joined text: a short word inside a longer one is left
    special_pdf(tmp_path / "page.pdf", [(40, 60, f"Lee{ZWSP}dsville Flee{ZWJ}t"), (40, 80, "Paid to Lee on account"),
                                         (40, 100, f"4/1{ZWSP}2/1980 1,2{ZWSP}12.12")])
    with pymupdf.open(tmp_path / "page.pdf") as doc:
        page = doc[0]
        hidden = [box for box, _ in find_terms(page, Rules(["Lee", "12"], []))]
        assert len(hidden) == 1 and hidden[0].y0 > 70 and hidden[0].y1 < 85, hidden


def test_twelve_is_never_found_through_a_hyphen_between_its_digits(tmp_path):
    make_pdf(tmp_path / "page.pdf", [(40, 60, "Account no. 1-2"), (40, 80, "Account no.  12")])
    with pymupdf.open(tmp_path / "page.pdf") as doc:
        hidden = [box for box, _ in find_terms(doc[0], Rules(["12"], []))]
        assert len(hidden) == 1 and hidden[0].y0 > 70, hidden


# --- what reads text without a page: a scan's OCR words, a Markdown text, a file name --------------

def _words(*texts):
    out, x = [], 10.0
    for t in texts:
        out.append(Word(x, 10.0, x + 8 * len(t), 20.0, t, 9.0, 0, None))
        x += 8 * len(t) + 6
    return out


@pytest.mark.parametrize("texts", [("Ｊordan", "Sample"), ("Jor­dan", "Sample"), ("Jor​dan", "Sample"),
                                   ("JORDAN", "SAMPLE"), ("José",), ("Griﬃn",)])
def test_ocr_words_are_matched_however_they_are_written(texts):
    rules = Rules(["Jordan Sample", "José", "Griffin"], [])
    assert match_boxes(_words(*texts), rules)


def test_an_ocr_ssn_with_another_dash_matches_its_pattern():
    assert match_boxes(_words("900‑11‑2222"), Rules([], [PATTERN["ssn"]]))


def test_a_kept_string_is_kept_however_it_is_printed():
    rules = Rules([], [PATTERN["ssn"]], keep=["900-11-2222"])
    assert not match_boxes(_words("900‑11‑2222"), rules)
    assert rules.kept("900\u201111\u20112222")


@pytest.mark.parametrize("stem", ["José Sample W-2", "Jor­dan Sample W-2", "Ｊordan Sample W-2",
                                  "josé_sample W-2", "Griﬃn W-2"])
def test_a_file_name_is_hidden_however_it_is_written(stem):
    rules = Rules(["José Sample", "Jordan Sample", "Griffin"], [])
    assert safe_stem(stem, rules) in ("REDACTED W-2",), safe_stem(stem, rules)


def test_a_markdown_text_is_hidden_however_it_is_written():
    rules = Rules(["Jordan Sample"], [PATTERN["ssn"]])
    text, n = redact_text("| name<br>Jor­dan Sample | a SSN<br>900‑11‑2222 |", rules)
    assert text == "| name<br>REDACTED | a SSN<br>REDACTED |" and n == 2, text


def test_fold_reads_every_form_alike():
    fold = redact.fold
    assert fold("Griﬃn") == fold("GRIFFIN") == fold("gri­f​fin") == "griffin"
    assert fold("José") == fold("JOSÉ") and fold("Groß") == fold("GROSS")
    assert fold("a b‑c–d  e") == "a b-c-d e"


def test_a_literal_that_folds_to_nothing_is_found_nowhere(tmp_path):
    make_pdf(tmp_path / "page.pdf", [(40, 60, "Jordan Sample")])
    assert redact._loose("​") is None and redact._loose("-") is None
    with pymupdf.open(tmp_path / "page.pdf") as doc:
        assert redact._Text(doc[0]).loose("​­") == []


@pytest.mark.parametrize("below", ["321.09", "1 Interest income", "12 Wages 4,100.00"])
def test_a_pattern_never_reaches_across_a_line_into_the_next_blocks_figure(tmp_path, below):
    # the folded page keeps each line's end: a masked account number at the end of one text block
    # never takes the box number or the figure that starts the next
    lines = [(40, 100, "RECIPIENT'S account no. ****4321"), (40, 114, below), (40, 140, "RECIPIENT'S name"),
             (40, 154, "Jordan Sample")]
    text = copy_of(tmp_path, lines, Rules(["Jordan Sample"], [PATTERN["masked-account"]]), make_pdf)
    assert "4321" not in text and below in text, text


def test_a_hyphen_at_a_lines_end_joins_letters_never_digits(tmp_path):
    make_pdf(tmp_path / "page.pdf", [(40, 60, "Ref 12345-"), (40, 74, "6789 due")])
    with pymupdf.open(tmp_path / "page.pdf") as doc:
        folded = redact._Text(doc[0]).folded.text
        assert "12345-\n6789" in folded and not find_terms(doc[0], Rules([], [PATTERN["nine-digits"]]))


def test_a_label_finds_a_value_printed_with_the_issues_shapes(tmp_path):
    lines = [(40, 100, "RECIPIENT'S name"), (40, 114, f"Jor{SOFT}dan Sam{ZWSP}ple"), (40, 128, f"Riley Gri{FFI}n"),
             (320, 100, "1 Interest income"), (320, 114, "321.09")]
    text = copy_of(tmp_path, lines, Rules([], [], ["Name"]))
    assert_gone(text, "Jor", "dan", "Sam", "ple", "Riley", "Gri", "ﬃ")


# --- a name broken over two lines, found by where the lines are, not their order in the file -------

def _two_pages(path, first, second):
    doc = pymupdf.open()
    for lines in (first, second):
        page = doc.new_page(width=612, height=792)
        for x, y, text in lines:
            page.insert_text((x, y), text, fontsize=9)
    doc.save(path)
    doc.close()


def test_a_name_broken_over_lines_with_another_columns_line_between_them_in_the_file(tmp_path):
    # drawn in the order: the name's first line, the figure in the next column, the name's end
    lines = [(40, 100, "RECIPIENT'S name"), (40, 114, "Casey Exam-"), (320, 114, "321.09"), (40, 128, "ple"),
             (320, 100, "1 Interest income")]
    text = copy_of(tmp_path, lines, Rules(["Casey Example"], []), make_pdf)
    assert_gone(text, "Casey", "Exam", "ple")


def test_a_name_broken_over_a_page_break_is_hidden_on_both_pages(tmp_path):
    (tmp_path / "originals").mkdir()
    _two_pages(tmp_path / "originals" / "statement.pdf",
               [(40, 100, "1 Interest income 321.09"), (40, 770, "RECIPIENT'S name Casey Exam-")],
               [(40, 40, "ple"), (40, 60, "2 Early withdrawal penalty 12.00")])
    [done] = redact_folder(tmp_path, Rules(["Casey Example"], []))["files"]
    assert done["status"] == "written", done
    text = text_of(tmp_path / "redacted" / done["output"])
    assert "Exam" not in text and "ple\n" not in text and "Casey" not in text, text
    assert "321.09" in text and "12.00" in text and "RECIPIENT'S name" in text, text


@pytest.mark.parametrize("first, second", [
    (f"Casey Exam-{ZWSP}", "ple"),                    # a mark that prints nothing after the hyphen
    (f"Casey Exam{EN_DASH}", "ple"),                  # an en dash at the line's end
    ("Casey Exam-", " ple"),                          # the next line starts with a space
], ids=["zwsp-after-hyphen", "en-dash", "leading-space"])
def test_a_name_broken_over_lines_in_other_shapes_is_hidden(tmp_path, first, second):
    text = copy_of(tmp_path, statement([(40, 114, first), (40, 128, second)]), Rules(["Casey Example"], []))
    assert_gone(text, "Casey", "Exam", "ple")


def test_a_line_ending_in_a_hyphen_is_never_joined_to_text_far_away(tmp_path):
    # the next line in the file is 300 pt away in another column; the one below starts another word
    make_pdf(tmp_path / "page.pdf", [(40, 100, "Total for Exam-"), (300, 400, "ple of unrelated text"),
                                     (40, 114, "Casey Wages 51,200.00")])
    with pymupdf.open(tmp_path / "page.pdf") as doc:
        folded = redact._Text(doc[0]).folded.text
        assert "examp" not in folded, folded
        # a literal's pieces are found by the literal, wherever they are (`_Text.completed`): both
        # are hidden, and only they
        found = find_terms(doc[0], Rules(["Example"], []))
        assert len(found) == 2 and not find_terms(doc[0], Rules(["Examples"], []))


# --- a folded match is hidden whole, a part found as printed never stands for it -------------------

def test_an_email_address_with_a_zero_width_space_inside_is_hidden_whole(tmp_path):
    lines = [(40, 100, "RECIPIENT'S name"), (40, 114, f"Contact: jordan.sam{ZWSP}ple@example.com"),
             (320, 100, "1 Interest income"), (320, 114, "321.09")]
    text = copy_of(tmp_path, lines, Rules([], [PATTERN["email"]]))
    assert_gone(text, "jordan", "sam", "ple@", "example.com")


# --- quotation marks --------------------------------------------------------------------------------

@pytest.mark.parametrize("printed", ["Riley O\x92Brien", "Riley O\x91Brien"], ids=["u2019", "u2018"])
def test_a_name_printed_with_a_curly_apostrophe_is_hidden(tmp_path, printed):
    text = copy_of(tmp_path, statement([(40, 114, printed)]), Rules(["Riley O'Brien"], []))
    assert_gone(text, "Riley", "Brien")


def test_fold_reads_every_apostrophe_and_quotation_mark_alike():
    fold = redact.fold
    assert fold("O’Brien") == fold("O‘Brien") == fold("Oʼbrien") == fold("O'Brien") == "o'brien"
    assert fold("“Casey”") == fold('"Casey"') == '"casey"'


# --- a person's own regular expression on a scan's words, as written and as folded ----------------

@pytest.mark.parametrize("pattern, texts", [
    ("Müller", ("Herr", "Müller")),
    (r"Straße\s+\d+", ("Straße", "12")),
    ("José", ("José",)),
    (r"\d{3}–\d{4}", ("555–0134",)),
], ids=["umlaut", "sharp-s", "accent", "en-dash"])
def test_a_regular_expression_of_ones_own_matches_ocr_words_as_written(pattern, texts):
    assert match_boxes(_words(*texts), Rules([], [pattern]))


def test_ocr_words_with_a_curly_apostrophe_match_a_name_written_straight():
    assert match_boxes(_words("Riley", "O’Brien"), Rules(["Riley O'Brien"], []))


def test_a_scan_no_rule_matches_is_not_copied_over_unredacted(tmp_path, monkeypatch):
    # what OCR reads may miss a name: a scan nothing matched in is never put in redacted/ as it is
    from PIL import Image
    from ytax_paperwork import words
    from ytax_paperwork.words import Page
    (tmp_path / "originals").mkdir()
    Image.new("RGB", (850, 1100), "white").save(tmp_path / "originals" / "photo.png", dpi=(100, 100))
    read = [Page(0, 612, 792, [Word(40, 50, 200, 62, "321.09", 9, 0)], "OCR")]
    monkeypatch.setattr(words, "read_pages", lambda path, **kw: read)
    [done] = redact_folder(tmp_path, Rules(["Casey Example"], []))["files"]
    assert done["status"] == "not written" and "no rule matched" in done["reason"], done
    assert not list((tmp_path / "redacted").iterdir())


# --- a file name: folded, and never a path ---------------------------------------------------------

@pytest.mark.parametrize("stem, rule", [("Riley O’Brien W-2", "Riley O'Brien"), ("RILEY GROSS W-2", "Riley Groß"),
                                        ("Casey Exam­ple W-2", "Casey Example"), ("casey_example W-2", "Casey Example")])
def test_a_file_name_is_hidden_as_fold_reads_it(stem, rule):
    assert safe_stem(stem, Rules([rule], [])) == "REDACTED W-2"


@pytest.mark.parametrize("stem", ["．．／．．／escaped", "tax：2025", "w2＼x", "..", ".", "a/b", "c:\\x", "a\x00b",
                                  "　", "x\u202eb"])
def test_a_file_name_never_becomes_a_path_however_it_is_written(stem):
    got = safe_stem(stem, Rules(["Casey Example"], []))
    assert got and got not in (".", "..") and not set(got) & set("/\\:*?\"<>|\x00") and got.isprintable(), got
    assert not got.startswith(".") and got == got.strip(" ."), got


@pytest.mark.parametrize("stem", ["CON", "nul", "com1", "LPT9", "aux.final", "Prn ", "name. "])
def test_a_windows_reserved_name_is_never_a_copys_name(stem):
    got = safe_stem(stem, Rules([], []))
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(10)), *(f"LPT{n}" for n in range(10))}
    assert got.split(".")[0].strip().upper() not in reserved and got == got.rstrip(" ."), got


def test_a_copy_is_written_inside_redacted_whatever_its_original_is_named(tmp_path):
    work = tmp_path / "work"
    (work / "originals" / "．．").mkdir(parents=True)
    make_pdf(work / "originals" / "．．／．．／escaped.pdf", [(40, 60, "Casey Example"), (40, 74, "321.09")])
    make_pdf(work / "originals" / "．．" / "deeper.pdf", [(40, 60, "Casey Example"), (40, 74, "321.09")])
    files = redact_folder(work, Rules(["Casey Example"], []))["files"]
    assert [f["status"] for f in files] == ["written", "written"], files
    inside = (work / "redacted").resolve()
    for f in files:
        assert (work / "redacted" / f["output"]).resolve().is_relative_to(inside), f
    assert sorted(p.name for p in tmp_path.rglob("*.pdf") if not p.resolve().is_relative_to(work.resolve())) == []


def test_a_copys_place_outside_redacted_is_refused(tmp_path, monkeypatch):
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "a.pdf", [(40, 60, "Casey Example")])
    monkeypatch.setattr(redact, "safe_stem", lambda stem, rules: "../escaped")
    [done] = redact_folder(tmp_path, Rules(["Casey Example"], []))["files"]
    assert done["status"] == "not written" and "outside" in done["reason"], done
    assert not (tmp_path / "escaped.pdf").exists()


# --- the copy read again another way: what the reader that placed the boxes cannot see -------------

def _raw_pdf(path, ops):
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    font = doc.get_new_xref()
    doc.update_object(font, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    doc.xref_set_key(page.xref, "Resources", f"<< /Font << /FX {font} 0 R >> >>")
    contents = doc.get_new_xref()
    doc.update_object(contents, "<<>>")
    doc.update_stream(contents, ops.encode("latin-1"))
    doc.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
    doc.save(path)
    doc.close()


FIGURE_OPS = "BT /FX 10 Tf 300 692 Td (Wages 51,200.00) Tj ET\n"


@pytest.mark.parametrize("ops", [
    # drawn as the name, read as another word (its ActualText): the page's readers see `Recipient`
    "/Span <</ActualText (Recipient)>> BDC BT /FX 10 Tf 40 692 Td (Casey Example) Tj ET EMC",
    # read as the name with a soft hyphen the reader drops part of
    "/Span <</ActualText (Casey Exam\\255ple)>> BDC BT /FX 10 Tf 40 692 Td (Recipient) Tj ET EMC",
], ids=["actualtext-hides-the-drawn-name", "actualtext-with-a-soft-hyphen"])
def test_a_name_only_another_reading_finds_is_never_copied_over_or_written(tmp_path, ops):
    (tmp_path / "originals").mkdir()
    _raw_pdf(tmp_path / "originals" / "statement.pdf", FIGURE_OPS + ops)
    [done] = redact_folder(tmp_path, Rules(["Casey Example"], []))["files"]
    assert done["status"] == "not written" and "another reading" in done["reason"], done
    assert not list((tmp_path / "redacted").iterdir())


def test_the_copy_is_refused_when_another_reading_still_finds_a_name(tmp_path, monkeypatch):
    # the reader that places the boxes misses the name (made to, here); pdfium and the page's
    # own drawing instructions do not
    (tmp_path / "originals").mkdir()
    _raw_pdf(tmp_path / "originals" / "statement.pdf",
             FIGURE_OPS + "BT /FX 10 Tf 40 692 Td (Casey Example) Tj ET\nBT /FX 10 Tf 40 640 Td (Casey Example) Tj ET")
    real = redact.find_terms

    def one_only(page, rules, *a, **kw):
        return real(page, rules, *a, **kw)[:1]
    monkeypatch.setattr(redact, "find_terms", one_only)
    monkeypatch.setattr(redact.Rules, "left_on", lambda self, page, *a, **kw: [])
    [done] = redact_folder(tmp_path, Rules(["Casey Example"], []))["files"]
    assert done["status"] == "not written" and "another reading" in done["reason"], done


def test_another_reading_finds_a_pattern_and_a_short_word_but_never_a_kept_string(tmp_path):
    _raw_pdf(tmp_path / "a.pdf", FIGURE_OPS + "BT /FX 10 Tf 40 692 Td [(900-1) -20 (1-2222)] TJ ET\n"
             "BT /FX 10 Tf 40 640 Td (Lee) Tj ET\nBT /FX 10 Tf 40 600 Td (Leesville 12) Tj ET")
    found = redact.other_reading(tmp_path / "a.pdf", Rules(["Lee", "12"], [PATTERN["ssn"]]))
    assert {x["rule"] for x in found} == {"Lee", PATTERN["ssn"]}, found
    assert not redact.other_reading(tmp_path / "a.pdf", Rules(["Lee"], [PATTERN["ssn"]], keep=["900-11-2222", "Lee"]))


# --- the joins' edges ----------------------------------------------------------------------------

def test_a_broken_word_joins_the_nearest_line_below_in_its_column_only(tmp_path):
    # below and close, but in the next column; then two lines below in its own column, the nearer
    make_pdf(tmp_path / "page.pdf", [(40, 100, "Casey Exam-"), (200, 112, "plea"), (40, 112, "ple"), (40, 122, "pled"),
                                     (40, 160, "plex")])
    with pymupdf.open(tmp_path / "page.pdf") as doc:
        folded = redact._Text(doc[0]).folded.text
    assert "casey example\n" in folded and "exampled" not in folded and "examplea" not in folded, folded


def test_a_page_break_with_nothing_in_the_column_on_the_next_page_joins_nothing(tmp_path):
    _two_pages(tmp_path / "a.pdf", [(40, 770, "Casey Exam-")], [(400, 40, "ple")])
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        assert [o[:2] for o in redact._over_pages(doc)] == [(None, None), (None, None)]


def test_a_match_all_on_the_other_page_has_no_place_on_this_one(tmp_path):
    _two_pages(tmp_path / "a.pdf", [(40, 770, "Casey Exam-")], [(40, 40, "ple Sample")])
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        over = redact._over_pages(doc)
        folded = redact._Text(doc[0], over[0]).folded
    assert folded.text == "casey example sample\n"
    import re
    assert folded.places(re.compile("ple")) == [] and folded.boxes(11, 13) == [] and len(folded.boxes(6, 13)) == 1


def test_another_reading_skips_a_literal_that_folds_to_nothing(tmp_path):
    _raw_pdf(tmp_path / "a.pdf", FIGURE_OPS)
    assert redact.other_reading(tmp_path / "a.pdf", Rules(["​­"], [])) == []


def test_a_file_names_overlapping_matches_and_a_literal_of_marks_only():
    assert safe_stem("Casey Example W-2", Rules(["Casey Example", "Example W"], [])) == "REDACTED-2"
    assert safe_stem("a - b", Rules(["-", " _ "], [])) == "a - b"


def test_a_copy_over_whose_place_is_refused_is_not_written(tmp_path, monkeypatch):
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "interest.pdf", [(40, 60, "1 Interest income"), (40, 74, "321.09")])
    real, calls = redact._place, []

    def second_refused(*args):
        calls.append(1)
        if len(calls) == 2:
            raise redact.ReviewRequired("redacted/interest.pdf is a file ytax-paperwork did not write")
        return real(*args)
    monkeypatch.setattr(redact, "_place", second_refused)
    [done] = redact_folder(tmp_path, Rules(["Casey Example"], []))["files"]
    assert done["status"] == "not written" and "no rule matched" in done["reason"] and "did not write" in done["reason"]


def test_digits_a_font_draws_as_letters_are_read_as_those_letters(tmp_path):
    # its own encoding draws letters for the digits' codes: `123-45-6789` in the file is not an SSN,
    # and the drawing instructions read through the glyph names say so
    (tmp_path / "originals").mkdir()
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    font = doc.get_new_xref()
    diffs = " ".join(f"{48 + i} /{chr(65 + i)}" for i in range(10))
    doc.update_object(font, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding << /Type /Encoding "
                            f"/BaseEncoding /WinAnsiEncoding /Differences [ {diffs} ] >> >>")
    doc.xref_set_key(page.xref, "Resources", f"<< /Font << /FX {font} 0 R >> >>")
    contents = doc.get_new_xref()
    doc.update_object(contents, "<<>>")
    doc.update_stream(contents, b"BT /FX 9 Tf 40 700 Td (Code 123-45-6789) Tj ET\nBT /FX 9 Tf 40 680 Td (Casey Example) Tj ET")
    doc.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
    doc.save(tmp_path / "originals" / "a.pdf")
    [done] = redact_folder(tmp_path, Rules(["Casey Example"], [PATTERN["ssn"]]))["files"]
    assert done["status"] == "written", done
    assert "Code BCD-EF-GHIJ" in text_of(tmp_path / "redacted" / done["output"])
    with pymupdf.open(tmp_path / "originals" / "a.pdf") as doc:
        assert redact._drawn_text(doc[0]).splitlines() == ["Code BCD-EF-GHIJ", "Casey Example"]


def test_what_the_page_reader_named_on_one_page_is_still_looked_for_on_the_others(tmp_path, monkeypatch):
    (tmp_path / "originals").mkdir()
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page(width=612, height=792).insert_text((40, 60), "Code QX-77", fontsize=9)
    doc.save(tmp_path / "originals" / "two.pdf")
    left = redact.Rules.left_on
    # the page reader names what is left on page 1, and misses (made to) what is left on page 2
    monkeypatch.setattr(redact.Rules, "left_on", lambda self, page, *a: left(self, page, *a) if page.number == 0 else [])
    monkeypatch.setattr(redact, "find_terms", lambda page, rules, *over: [])
    # (a regular expression of one's own: what is left of it is named, not refused, on page 1)
    [done] = redact_folder(tmp_path, Rules([], [r"QX-\d+"]))["files"]
    assert done["status"] == "not written" and "another reading of the copy" in done["reason"], done
    assert done["reason"].endswith("on page 2"), done


def test_a_composite_fonts_codes_are_never_read_as_letters():
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((40, 60), "Casey Example", fontsize=9)                       # Helvetica, WinAnsi
    page.insert_text((40, 80), "Casey Example", fontsize=9, fontname="china-s")   # a composite font
    fonts = {name: kind for _, _, kind, _, name, *_ in page.get_fonts(full=True)}
    assert sorted(fonts.values()) == ["Type0", "Type1"], fonts
    codes = redact._font_codes(page)
    assert {n.decode() for n, c in codes.items() if c is not None} == {n for n, k in fonts.items() if k == "Type1"}
    assert {n.decode() for n, c in codes.items() if c is None} == {n for n, k in fonts.items() if k == "Type0"}
    assert redact._drawn_text(page).splitlines() == ["Casey Example"]



# --- a font with its own encoding, read through its glyph names ------------------------------------

DIFFERENCES = "<< /Type /Encoding /BaseEncoding /WinAnsiEncoding /Differences [ 1 /ffi ] >>"
ROT13 = {b: chr((b - base + 13) % 26 + base) for base in (65, 97) for b in range(base, base + 26)}


def _font_pdf(path, pages, encoding="/WinAnsiEncoding", indirect=False, says=None, face="Helvetica"):
    """A PDF of `pages` (each page's drawing instructions) in a Helvetica of `encoding`, given in
    the font or as an object of its own (`indirect`); `says`: a ToUnicode map giving these
    characters for these codes, whatever the font draws."""
    doc = pymupdf.open()
    font = doc.get_new_xref()
    if indirect:
        enc = doc.get_new_xref()
        doc.update_object(enc, encoding)
        encoding = f"{enc} 0 R"
    tounicode = ""
    if says:
        cmap = doc.get_new_xref()
        doc.update_object(cmap, "<<>>")
        pairs = {b: chr(b) for b in range(32, 127)} | says
        items = [f"<{b:02X}> <{ord(c):04X}>" for b, c in pairs.items()]
        body = "\n".join(f"{len(items[i:i + 100])} beginbfchar\n" + "\n".join(items[i:i + 100]) + "\nendbfchar"
                         for i in range(0, len(items), 100))
        doc.update_stream(cmap, ("/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /X def "
                                 "/CMapType 2 def\n1 begincodespacerange <00> <FF> endcodespacerange\n" + body
                                 + "\nendcmap end end").encode())
        tounicode = f" /ToUnicode {cmap} 0 R"
    encoding = f" /Encoding {encoding}" if encoding else ""
    doc.update_object(font, f"<< /Type /Font /Subtype /Type1 /BaseFont /{face}{encoding}{tounicode} >>")
    for ops in pages:
        page = doc.new_page(width=612, height=792)
        doc.xref_set_key(page.xref, "Resources", f"<< /Font << /FX {font} 0 R >> >>")
        contents = doc.get_new_xref()
        doc.update_object(contents, "<<>>")
        doc.update_stream(contents, ops.encode("latin-1"))
        doc.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
    doc.save(path)
    doc.close()


def _refused(tmp_path, pages, rules=None, **font):
    (tmp_path / "originals").mkdir(parents=True)
    _font_pdf(tmp_path / "originals" / "statement.pdf", pages, **font)
    [done] = redact_folder(tmp_path, rules or Rules(["Casey Example"], []))["files"]
    return done


HIDDEN = "/Span <</ActualText (Recipient)>> BDC BT /FX 10 Tf 40 692 Td (Casey Example) Tj ET EMC\n"


@pytest.mark.parametrize("indirect", [False, True], ids=["in-the-font", "an-object-of-its-own"])
def test_a_name_drawn_in_a_font_with_its_own_differences_under_other_text_is_never_copied(tmp_path, indirect):
    done = _refused(tmp_path, [FIGURE_OPS + HIDDEN], encoding=DIFFERENCES, indirect=indirect)
    assert done["status"] == "not written" and "another reading" in done["reason"], done


def test_a_character_map_that_says_other_letters_than_a_differences_font_draws_is_caught(tmp_path):
    done = _refused(tmp_path, [FIGURE_OPS + "BT /FX 10 Tf 40 692 Td (Casey Example) Tj ET\n"],
                    encoding=DIFFERENCES, says=ROT13)
    assert done["status"] == "not written" and "another reading" in done["reason"], done


@pytest.mark.parametrize("encoding", ["/WinAnsiEncoding", DIFFERENCES], ids=["plain", "differences"])
def test_a_name_under_other_text_beside_the_same_name_printed_plainly_refuses_the_copy(tmp_path, encoding):
    # the name printed is found and hidden; the same name drawn under ActualText is not, and the
    # name's being found once on the page never lets the other pass
    done = _refused(tmp_path, [FIGURE_OPS + "BT /FX 10 Tf 40 600 Td (Casey Example) Tj ET\n" + HIDDEN],
                    encoding=encoding)
    assert done["status"] == "not written" and "another reading of the copy" in done["reason"], done


def test_a_glyph_name_with_no_character_known_for_it_is_read_as_unreadable(tmp_path):
    # `g12` names no character: its code reads as the replacement mark, never as the base
    # encoding's `A`; `uni0043` and `c.sc` read as the characters they name
    _font_pdf(tmp_path / "a.pdf", ["BT /FX 10 Tf 40 692 Td (ABC) Tj ET"],
              encoding="<< /Type /Encoding /BaseEncoding /WinAnsiEncoding /Differences [ 65 /g12 /uni0043 /c.sc ] >>")
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        assert redact._drawn_text(doc[0]) == "�Cc"


def test_a_font_with_no_base_encoding_reads_its_other_codes_as_standard_encodings(tmp_path):
    _font_pdf(tmp_path / "a.pdf", ["BT /FX 10 Tf 40 692 Td (Casey \\001) Tj ET"],
              encoding="<< /Type /Encoding /Differences [ 1 /ffi ] >>")
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        assert redact._drawn_text(doc[0]) == "Casey ﬃ"


# --- a name broken over lines however they are laid out: the term's pieces --------------------------

def T(x, y, text, size=10):
    return f"BT /FX {size} Tf {x} {792 - y} Td ({text}) Tj ET\n"


WAGES = T(300, 300, "Wages 51,200.00")
LAYOUTS = {
    "wide-leading": [WAGES + T(40, 100, "Casey Exam-") + T(40, 130, "ple")],
    "wider-leading": [WAGES + T(40, 100, "Casey Exam-") + T(40, 145, "ple")],
    "column-wrap": [WAGES + T(40, 700, "Casey Exam-") + T(320, 60, "ple")],
    "running-header-over-a-page-break": [WAGES + T(40, 700, "Casey Exam-"),
                                         T(40, 40, "Statement of account") + T(40, 80, "ple") + T(300, 300, "Other 1.00")],
    "same-baseline-neighbour-after": [WAGES + T(40, 100, "Casey Exam-") + T(100, 100, "Box 1") + T(40, 114, "ple")],
    "same-baseline-neighbour-before": [WAGES + T(200, 100, "Casey Exam-") + T(170, 114, "Box 1") + T(200, 114, "ple")],
    "caption-between": [WAGES + T(40, 100, "Casey Exam-") + T(40, 107, "b Employer name", 5) + T(40, 118, "ple")],
    "three-lines": [WAGES + T(40, 100, "Ca-") + T(40, 114, "sey Exam-") + T(40, 128, "ple")],
}


@pytest.mark.parametrize("layout", list(LAYOUTS), ids=list(LAYOUTS))
def test_a_name_broken_over_lines_in_any_layout_is_hidden_whole(tmp_path, layout):
    (tmp_path / "originals").mkdir()
    _font_pdf(tmp_path / "originals" / "statement.pdf", LAYOUTS[layout])
    [done] = redact_folder(tmp_path, Rules(["Casey Example"], []))["files"]
    assert done["status"] == "written" and not done["still_matching"], done
    text = text_of(tmp_path / "redacted" / done["output"])
    for piece in ("Casey", "Exam", "ple", "sey"):
        assert piece.casefold() not in text.casefold(), (piece, text)
    for kept in ("Wages 51,200.00", "Box 1", "b Employer name", "Statement of account", "Other 1.00"):
        assert kept in text or not any(kept in ops for ops in LAYOUTS[layout]), (kept, text)


@pytest.mark.parametrize("lines", [
    [(40, 100, "Casey Exam-"), (40, 400, "please sample")],        # the end starts a longer word
    [(40, 100, "Casey Exam-"), (40, 400, "sample ple-")],          # nor a hyphen's
    [(40, 100, "Casey"), (40, 400, "ple")],                        # no hyphen: no piece
    [(40, 100, "Lacey Exam-"), (40, 400, "ple")],                  # not at the name's start
    [(40, 100, "Ann Smith-Brown"), (40, 400, "Jones")],            # the term's own hyphen, mid-line
], ids=["longer-word", "hyphen-after", "no-hyphen", "not-its-start", "its-own-hyphen-mid-line"])
def test_pieces_that_do_not_complete_a_term_are_left(tmp_path, lines):
    make_pdf(tmp_path / "a.pdf", lines)
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        assert find_terms(doc[0], Rules(["Casey Example", "Ann Smith-Jones"], [])) == []


def test_a_term_broken_at_its_own_hyphen_at_a_lines_end_is_hidden(tmp_path):
    make_pdf(tmp_path / "a.pdf", [(40, 100, "Ann Smith-"), (40, 400, "Jones")])
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        found = find_terms(doc[0], Rules(["Ann Smith-Jones"], []))
    assert len(found) == 2 and {t for _, t in found} == {"Ann Smith-Jones"}


def test_a_short_word_or_a_number_is_never_completed_from_pieces(tmp_path):
    make_pdf(tmp_path / "a.pdf", [(40, 100, "Code L-"), (40, 400, "i 1-"), (40, 420, "2 more")])
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        assert find_terms(doc[0], Rules(["Li", "12"], [])) == []


def test_another_reading_completes_a_term_from_its_pieces_too(tmp_path):
    _font_pdf(tmp_path / "a.pdf", LAYOUTS["running-header-over-a-page-break"])
    assert redact.other_reading(tmp_path / "a.pdf", Rules(["Casey Example"], [])) == [
        {"page": 1, "rule": "Casey Example"}]
    assert redact.other_reading(tmp_path / "a.pdf", Rules(["Casey Examples"], [])) == []


def test_a_match_the_page_reader_names_as_left_exempts_only_its_own_place(tmp_path, monkeypatch):
    # the reader that places the boxes misses a match of one's own regular expression (made to,
    # here) and names it as left: the copy is kept with it named; the same text drawn under
    # ActualText elsewhere on the page is another place, and refuses the copy
    monkeypatch.setattr(redact, "find_terms", lambda page, rules, *over: [])
    rules = Rules([], [r"QX-\d+"])
    printed = FIGURE_OPS + "BT /FX 10 Tf 40 600 Td (Code QX-77) Tj ET\n"
    done = _refused(tmp_path / "one", [printed], rules)
    assert done["status"] == "written" and done["still_matching"], done
    hidden = "/Span <</ActualText (Recipient)>> BDC BT /FX 10 Tf 40 692 Td (QX-77) Tj ET EMC\n"
    done = _refused(tmp_path / "two", [printed + hidden], rules)
    assert done["status"] == "not written" and "another reading of the copy" in done["reason"], done


@pytest.mark.parametrize("stem, kept", [
    ("Casey.Example.W2", ".W2"), ("Example, Casey W2", " W2"), ("Example_Casey-W2", "-W2"),
    ("CaseyExample W2", " W2"), ("casey+example (W2)", " (W2)"), ("EXAMPLE.CASEY", ""),
])
def test_a_file_name_hides_a_name_whatever_separates_its_words_and_in_either_order(stem, kept):
    assert safe_stem(stem, Rules(["Casey Example"], [])) == "REDACTED" + kept


def test_a_file_name_keeps_words_that_only_share_a_names_letters():
    rules = Rules(["Casey Example"], [])
    assert safe_stem("Casey W2 Example", rules) == "Casey W2 Example"
    assert safe_stem("Caseys Example", rules) == "Caseys Example"


@pytest.mark.parametrize("face, encoding, read", [
    ("Helvetica", None, "Casey Example"),                     # a standard face: StandardEncoding
    ("ABCDEF+Sample-Face", None, ""),                         # its program's own encoding: not read
    ("Helvetica", "/Identity-H", ""),                         # a name no simple font's encoding has
], ids=["standard-face", "own-program", "unknown-name"])
def test_a_simple_font_with_no_encoding_of_its_own_is_read_only_in_a_standard_face(tmp_path, face, encoding, read):
    _font_pdf(tmp_path / "a.pdf", ["BT /FX 10 Tf 40 692 Td (Casey Example) Tj ET"], encoding=encoding, face=face)
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        assert redact._drawn_text(doc[0]) == read


def test_a_rest_that_is_a_common_word_is_hidden_only_where_it_starts_a_line(tmp_path):
    # `Quinn Holl-` / `and`: the line that starts with `and` is the name's end; `and` in the
    # middle of a sentence, on this page or the next, is another word and stays
    (tmp_path / "originals").mkdir()
    _font_pdf(tmp_path / "originals" / "statement.pdf", [
        WAGES + T(40, 100, "Interest and dividends") + T(40, 700, "Payer: Quinn Holl-") + T(320, 60, "and"),
        T(40, 60, "Fees and charges 12.00") + T(40, 80, "and more")])
    [done] = redact_folder(tmp_path, Rules(["Quinn Holland"], []))["files"]
    assert done["status"] == "written" and done["redactions"] == 3, done   # the head, and each line-start `and`
    with pymupdf.open(tmp_path / "redacted" / done["output"]) as doc:
        first, second = (page.get_text() for page in doc)
    assert "Interest and dividends" in first and "Quinn" not in first and "Holl" not in first, first
    assert "\nand\n" not in f"\n{first}" and "Fees and charges 12.00" in second and "more" in second, second
    assert "and more" not in second, second


# --- a number broken at its own hyphen; a name in three pieces or more -----------------------------

def test_a_number_broken_at_its_own_hyphen_is_hidden_both_pieces(tmp_path):
    (tmp_path / "originals").mkdir()
    _font_pdf(tmp_path / "originals" / "statement.pdf", [WAGES + T(40, 100, "SSN 900-11-") + T(40, 170, "2222")])
    [done] = redact_folder(tmp_path, Rules(["900-11-2222"], []))["files"]
    assert done["status"] == "written" and done["redactions"] == 2 and not done["still_matching"], done
    text = text_of(tmp_path / "redacted" / done["output"])
    assert "900" not in text and "2222" not in text and "SSN" in text and "51,200.00" in text, text


@pytest.mark.parametrize("lines", [
    [(40, 100, "SSN 900-11-"), (40, 170, "22223")],              # a longer number
    [(40, 100, "SSN 900-11-"), (40, 170, "Total 2222 units")],   # not where a line starts
    [(40, 100, "SSN 900-1"), (40, 170, "1-2222")],               # never inside a run of digits
], ids=["longer", "mid-line", "between-digits"])
def test_a_numbers_pieces_that_do_not_complete_it_are_left(tmp_path, lines):
    make_pdf(tmp_path / "a.pdf", lines)
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        assert find_terms(doc[0], Rules(["900-11-2222"], [])) == []


THREE = {
    "three-lines-out-of-order": [WAGES + T(40, 170, "ple") + T(40, 114, "Exam-") + T(40, 100, "Casey")],
    "three-lines-far": [WAGES + T(40, 100, "Casey") + T(40, 114, "Exam-") + T(40, 170, "ple")],
    "three-lines-two-columns": [WAGES + T(40, 690, "Casey") + T(40, 704, "Exam-") + T(320, 60, "ple")],
    "split-twice-far": [WAGES + T(40, 100, "Ca-") + T(40, 150, "sey Exam-") + T(40, 200, "ple")],
    "split-twice-in-a-word": [WAGES + T(40, 100, "Casey Ex-") + T(40, 150, "am-") + T(40, 200, "ple")],
    "split-twice-out-of-order": [WAGES + T(40, 200, "ple") + T(40, 100, "Casey Ex-") + T(40, 150, "am-")],
    "over-a-page-break": [WAGES + T(40, 690, "Casey") + T(40, 704, "Exam-"), T(40, 60, "ple") + T(300, 300, "Other 1.00")],
}


@pytest.mark.parametrize("layout", list(THREE), ids=list(THREE))
def test_a_name_in_three_pieces_is_hidden_whole(tmp_path, layout):
    (tmp_path / "originals").mkdir()
    _font_pdf(tmp_path / "originals" / "statement.pdf", THREE[layout])
    [done] = redact_folder(tmp_path, Rules(["Casey Example"], []))["files"]
    assert done["status"] == "written" and not done["still_matching"], done
    text = text_of(tmp_path / "redacted" / done["output"])
    for piece in ("Ca", "sey", "Ex", "am", "ple"):
        assert piece not in text, (piece, text)
    assert "Wages 51,200.00" in text


@pytest.mark.parametrize("lines", [
    [(40, 100, "Casey"), (40, 114, "Exam-"), (40, 400, "plenty")],   # no exact end
    [(40, 114, "Exam-"), (40, 170, "ple")],                           # no start
    [(40, 100, "Casey Smith"), (40, 114, "Exam-"), (40, 170, "ple")],  # its start does not end its line
    [(40, 100, "Casey"), (40, 400, "Example")],                       # no hyphen anywhere: no pieces
], ids=["no-end", "no-start", "start-mid-line", "no-hyphen"])
def test_pieces_that_are_not_one_exact_reading_of_the_name_are_left(tmp_path, lines):
    make_pdf(tmp_path / "a.pdf", lines)
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        assert redact._Text(doc[0]).completed("Casey Example") == []


def test_a_rule_still_printed_in_the_copy_refuses_it_and_another_kind_is_named(tmp_path, monkeypatch):
    # the reader that places the boxes misses everything (made to, here): a string of the rules or
    # an identifier's number left printed refuses the copy; a regular expression of one's own, or
    # another pattern, is named for the person, as before
    monkeypatch.setattr(redact, "find_terms", lambda page, rules, *over: [])
    for name, printed, rules in [
            ("literal", "Casey Example", Rules(["Casey Example"], [])),
            ("ssn", "SSN 900-28-0013", Rules([], [PATTERN["ssn"]])),
            ("ein", "EIN 12-3456789", Rules([], [PATTERN["ein"]])),
            ("nine", "TIN 900280013", Rules([], [PATTERN["nine-digits"]]))]:
        done = _refused(tmp_path / name, [FIGURE_OPS + f"BT /FX 10 Tf 40 600 Td ({printed}) Tj ET\n"], rules)
        assert done["status"] == "not written" and "still printed in the copy" in done["reason"], (name, done)
        assert printed.split()[-1] not in done["reason"]
    done = _refused(tmp_path / "own", [FIGURE_OPS + "BT /FX 10 Tf 40 600 Td (Code QX-77) Tj ET\n"],
                    Rules([], [r"QX-\d+"]))
    assert done["status"] == "written" and done["still_matching"], done


def test_a_piece_after_the_first_starts_a_line_or_a_run_never_inside_a_word():
    assert redact._piece_starts("  ab cd", {3, 4, 9}) == [2, 5]
