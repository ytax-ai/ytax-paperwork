# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Independently labeled synthetic fields and nearby text that should survive redaction."""
from __future__ import annotations

import json

import pymupdf
import pytest
from PIL import Image, ImageDraw

from ytax_paperwork import detection, redact, review
from ytax_paperwork.markdown import sources


def pdf(path, lines, rotation=0):
    with pymupdf.open() as doc:
        page = doc.new_page(width=612, height=792)
        for x, y, text in lines:
            page.insert_text((x, y), text)
        page.set_rotation(rotation)
        doc.save(path)


def detect(folder, previous=None):
    from ytax_paperwork import library

    rules = redact.Rules([], [p["regex"] for p in library.PATTERNS if p["id"] == "ssn"],
                         [lab["name"] for lab in library.LABELS] + ["Identity Protection PIN", "Routing number"])
    return review.find(folder, previous or {}, lambda *_: None, lambda *_: None, rules=rules)


def test_cli_applies_explicit_rules_even_after_a_review_finds_nothing(tmp_path, capsys):
    from ytax_paperwork import cli
    path = tmp_path / "originals" / "statement.pdf"
    path.parent.mkdir()
    pdf(path, [(40, 65, "Statement prepared for Jordan Sample"),
               (40, 95, "Dear Jordan, your total is 451.25")])
    files = detect(tmp_path)
    assert files[path.name]["items"] == []
    review.save(tmp_path, files)
    rules_path = tmp_path / redact.RULES_NAME
    rules_path.write_text(json.dumps({"configured": True, "literals": ["Jordan Sample", "Jordan"]}))
    assert cli.redact_command(["--folder", str(tmp_path)]) == 0
    [result] = json.loads(capsys.readouterr().out)["files"]
    assert result["status"] == "written" and result["redactions"] > 0
    [copy] = sources(tmp_path, "redacted")
    with pymupdf.open(copy) as doc:
        assert "Jordan" not in doc[0].get_text()
        assert "451.25" in doc[0].get_text()
    rules_path.write_text(json.dumps({"configured": True, "literals": ["Sample", "Jordan"]}))
    assert sources(tmp_path, "redacted") == []


def test_review_holds_zero_matches_until_explicit_confirmation(tmp_path):
    path = tmp_path / "originals" / "statement.pdf"
    path.parent.mkdir()
    pdf(path, [(40, 65, "Statement total"), (250, 65, "451.25")])
    files = detect(tmp_path)
    [held] = redact.redact_folder(tmp_path, redact.Rules(["Absent synthetic name"], []),
                                 reviewed=files)["files"]
    assert held["status"] == "not written" and "Nothing was hidden" in held["reason"]
    assert not list((tmp_path / "redacted").iterdir())
    review.confirm_empty(files[path.name], True)
    review.save(tmp_path, files)
    [confirmed] = redact.redact_folder(tmp_path, redact.Rules([], []), reviewed=review.load(tmp_path))["files"]
    assert confirmed["status"] == "copied" and confirmed["redactions"] == 0
    assert len(sources(tmp_path, "redacted")) == 1


def test_fields_are_found_and_only_the_labeled_occurrences_disappear(tmp_path):
    original = tmp_path / "originals" / "synthetic.pdf"
    original.parent.mkdir()
    pdf(original, [
        (40, 45, "Taxpayer name"), (200, 45, "Jordan Sample"),
        (40, 85, "Identity Protection PIN"), (40, 103, "406218"),
        (40, 140, "Routing number"), (40, 158, "900 280 014"),
        (40, 200, "Recipient's name"), (40, 218, "Casey Example"),
        (40, 236, "Dividend Reinvestment Summary"),
        (40, 275, "Date of birth"), (40, 293, "04/12/1980"), (300, 293, "Transaction date 04/12/1980"),
        (300, 310, "Invoice reference 04121980"),
        (40, 334, "Account number"), (40, 352, "AB123456"), (40, 370, "Ref 998877"),
        (40, 410, "Wages, tips, other compensation"), (300, 410, "51,200.00"),
    ])
    expected = {("Name", "Jordan Sample"), ("Name", "Casey Example"), ("IP PIN", "406218"),
                ("Routing number", "900 280 014"), ("Date of birth", "04/12/1980"), ("Account number", "AB123456")}
    files = detect(tmp_path)
    items = files[original.name]["items"]
    assert {(i["kind"], i["value"]) for i in items} == expected
    assert all(not i["review"] and i["action"] == "hide" for i in items)
    review.save(tmp_path, files)
    on_disk = review.load(tmp_path)
    assert all(not {"value", "label", "group_value"} & item.keys() for item in on_disk[original.name]["items"])
    assert all(i["action"] == "hide" for i in detect(tmp_path, on_disk)[original.name]["items"])
    result = redact.redact_folder(tmp_path, redact.Rules([], []), reviewed=on_disk)["files"][0]
    assert result["status"] == "written", result
    [copy] = sources(tmp_path, "redacted")
    with pymupdf.open(copy) as doc:
        text = doc[0].get_text()
    assert text.count("04/12/1980") == 1 and "Transaction date 04/12/1980" in text
    assert all(value not in text for kind, value in expected if kind != "Date of birth")
    assert all(keep in text for keep in ("Dividend Reinvestment Summary", "Invoice reference 04121980",
                                        "Ref 998877", "51,200.00"))
    # An edited decision invalidates the derivative before the next write.
    review.decide(on_disk, [items[0]["id"]], "reset")
    review.save(tmp_path, on_disk)
    assert sources(tmp_path, "redacted") == []
    assert redact.redact_folder(tmp_path, redact.Rules([], []), reviewed=on_disk)["files"][0]["status"] == "not written"
    assert not copy.exists()


def test_mixed_pdf_ocr_finds_image_field_under_a_selectable_header(tmp_path):
    path = tmp_path / "originals" / "mixed.pdf"
    path.parent.mkdir()
    with pymupdf.open() as raster, pymupdf.open() as doc:
        picture = raster.new_page(width=420, height=150)
        picture.insert_text((20, 40), "Recipient TIN: 900-28-0013", fontsize=22)
        pixmap = picture.get_pixmap(matrix=pymupdf.Matrix(2, 2))
        page = doc.new_page()
        page.insert_text((40, 52), "SYNTHETIC MIXED PDF")
        page.insert_image(pymupdf.Rect(40, 100, 460, 250), pixmap=pixmap)
        doc.save(path)
    assert detection.scan(path, include_ocr=False) == []
    files = detect(tmp_path)
    [item] = files[path.name]["items"]
    assert (item["kind"], item["value"], item["review"]) == ("Tax ID", "900-28-0013", True)
    review.decide(files, [item["id"]], "hide")
    result = redact.redact_folder(tmp_path, redact.Rules([], []), reviewed=files)["files"][0]
    assert result["status"] == "written", result
    copy = tmp_path / "redacted" / result["output"]
    assert "900-28-0013" not in [found.value for found in detection.scan(copy)]
    with pymupdf.open(copy) as doc:
        assert "SYNTHETIC MIXED PDF" in doc[0].get_text()


def test_uncertain_or_missing_fields_require_an_explicit_choice(tmp_path):
    path = tmp_path / "originals" / "incomplete.pdf"
    path.parent.mkdir()
    pdf(path, [(40, 50, "Routing number"), (40, 68, "900280013"),
               (40, 110, "Identity Protection PIN"), (40, 155, "900-28-0013"),
               (40, 235, "Payer's email"), (40, 255, "office@example.com")])
    files = detect(tmp_path)
    items = files[path.name]["items"]
    assert {item["kind"] for item in items} == {"Routing number", "IP PIN", "Tax ID"}
    assert all(item["review"] for item in items if item["kind"] != "Tax ID")
    pin = next(item for item in items if item["kind"] == "IP PIN")
    assert not pin["boxes"]
    assert pin["action"] is None
    with pytest.raises(redact.ReviewRequired, match="1 review item still needs"):
        review.regions(files[path.name], redact._digest(path))
    review.decide(files, [pin["id"]], "keep")
    assert pin["action"] == "keep"
    assert review.regions(files[path.name], redact._digest(path))
    review.decide(files, [pin["id"]], "hide")
    assert pin["action"] is None
    review.mark(files, path.name, 0, (0.1, 0.15, 0.3, 0.17), pin["id"])
    adjusted = (0.11, 0.15, 0.28, 0.17)
    review.mark(files, path.name, 0, adjusted, pin["id"])
    review.decide(files, [item["id"] for item in items if item is not pin], "keep")
    assert review.regions(files[path.name], redact._digest(path))[0] == [adjusted]
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(redact.ReviewRequired, match="again"):
        review.regions(files[path.name], redact._digest(path))


def test_comb_fields_and_repeated_names_get_separate_locations(tmp_path):
    path = tmp_path / "synthetic.pdf"
    pdf(path, [(40, 50, "Recipient TIN"), (40, 120, "Taxpayer name"), (180, 120, "Jordan Sample"),
               (40, 160, "Prepared for Sample, Jordan"), (40, 190, "Name of investment"),
               (40, 210, "Municipal Bond Fund"),
               *[(40 + i * 19, 68, digit) for i, digit in enumerate("900280013")]])
    items = detection.scan(path)
    assert {(item.kind, item.value, item.review) for item in items} == {
        ("Tax ID", "9 0 0 2 8 0 0 1 3", False),
        ("Name", "Jordan Sample", False),
        ("Name", "Sample, Jordan", True),
    }


def test_multiline_address_stops_at_a_tax_line(tmp_path):
    path = tmp_path / "synthetic.pdf"
    pdf(path, [(40, 50, "Recipient's name, address, and ZIP code"),
               (40, 66, "Casey Example"), (40, 82, "17 Example Lane"),
               (40, 98, "Sample Town, ST 00000"), (40, 114, "8 Other income"), (260, 114, "451.25")])
    assert {(item.kind, item.value) for item in detection.scan(path)} == {
        ("Name", "Casey Example"), ("Address", "17 Example Lane"), ("Address", "Sample Town, ST 00000"),
    }


@pytest.mark.parametrize("caption", ["Your first name and middle initial", "Employee's first name and initial"])
def test_printed_name_caption_leaves_the_initial_instruction_in_the_label(tmp_path, caption):
    path = tmp_path / "synthetic.pdf"
    pdf(path, [(40, 50, caption), (40, 67, "Jordan A."), (300, 50, "Last name"), (300, 67, "Sample")])
    names = {item.value for item in detection.scan(path) if item.kind == "Name" and item.boxes}
    assert names == {"Jordan A.", "Sample"}


def test_borrower_address_and_dependents_table(tmp_path):
    path = tmp_path / "synthetic.pdf"
    pdf(path, [(40, 50, "RECIPIENT'S/LENDER'S name, street address, city, state, ZIP"),
               (40, 65, "Anytown Example Savings Bank"), (40, 80, "200 Sample Avenue, Anytown, NY 00000"),
               (40, 140, "PAYER'S/BORROWER'S name, street address, city, state, ZIP"),
               (40, 155, "Jordan Sample"), (40, 170, "17 Example Lane, Anytown, NY 00000"),
               (40, 250, "Dependents (see instructions)"),
               (40, 267, "(1) First name"), (200, 267, "Riley"), (310, 267, "Casey"), (430, 267, "Avery"),
               (40, 284, "(2) Last name"), (200, 284, "Sample"), (310, 284, "Example"), (430, 284, "Madeup")])
    values = {item.value for item in detection.scan(path) if item.boxes}
    assert {"Jordan Sample", "17 Example Lane, Anytown, NY 00000", "Riley", "Casey", "Avery",
            "Sample", "Example", "Madeup"} <= values
    assert "Anytown Example Savings Bank" not in values


def test_letter_address_and_a_name_repeated_in_a_separate_original(tmp_path):
    first, second = (tmp_path / "originals" / name for name in ("letter.pdf", "notice.pdf"))
    first.parent.mkdir()
    pdf(first, [(40, 45, "Recipient name: Jordan Sample"), (40, 100, "17 Example Lane"),
                (40, 116, "Sample Town, ST 00000")])
    pdf(second, [(48, 104, "Prepared for Sample, Jordan."), (48, 125, "Your total is 451.25")])
    found = detect(tmp_path)
    assert {"Jordan Sample", "17 Example Lane", "Sample Town, ST 00000"} <= {
        item["value"] for item in found[first.name]["items"]
    }
    [repeated] = found[second.name]["items"]
    assert repeated["value"] == "Sample, Jordan" and repeated["review"] is True


def test_ssa_claim_number_and_w2_non_identifier_captions(tmp_path):
    path = tmp_path / "synthetic.pdf"
    pdf(path, [(40, 90, "BENEFICIARY'S social security number"), (40, 105, "900-28-0013"),
               (40, 130, "Claim number (use this number if you write to SSA)"), (40, 146, "900-28-0013A"),
               (40, 187, "3 Social security wages"), (40, 201, "51,200.00"),
               (40, 228, "4 Social security tax withheld"), (40, 243, "3,174.40"),
               (40, 270, "7 Social security tips"), (40, 285, "0.00")])
    found = detection.scan(path)
    assert {item.value for item in found} == {"900-28-0013", "900-28-0013A"}
    output = tmp_path / "copy.pdf"
    redact.redact_pdf(path, output, redact.Rules([], []),
                      areas={0: [box for item in found for box in item.boxes]})
    with pymupdf.open(output) as doc:
        text = doc[0].get_text()
    assert "900-28-0013" not in text
    assert all(amount in text for amount in ("51,200.00", "3,174.40", "0.00"))


def test_touching_w2_caption_is_preserved_and_the_selected_id_is_removed(tmp_path):
    path = tmp_path / "synthetic.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=612, height=792)
        page.insert_text((52, 427), "15 State Employer's state ID no.", fontsize=6.5)
        page.insert_text((74.56, 433), "00-0000056", fontsize=10)
        page.insert_text((294, 433), "9,217.00", fontsize=10)
        doc.save(path)
    item = next(item for item in detection.scan(path) if item.value == "00-0000056")
    output = tmp_path / "copy.pdf"
    redact.redact_pdf(path, output, redact.Rules([], []), areas={0: list(item.boxes)})
    with pymupdf.open(output) as doc:
        text = doc[0].get_text()
    assert "State Employer's state ID no." in text and "00-0000056" not in text and "9,217.00" in text


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_display_coordinates_map_back_to_rotated_pdf_pages(tmp_path, rotation):
    path = tmp_path / "rotated.pdf"
    pdf(path, [(50, 80, "Secret text"), (200, 160, "Keep 123.45")], rotation)
    with pymupdf.open(path) as doc:
        page = doc[0]
        displayed = page.search_for("Secret text")[0] * page.rotation_matrix
        area = detection.relative(displayed, page.rect.width, page.rect.height)
    output = tmp_path / "copy.pdf"
    redact.redact_pdf(path, output, redact.Rules([], []), areas={0: [area]})
    with pymupdf.open(output) as doc:
        text = doc[0].get_text()
    assert "Secret" not in text and "Keep 123.45" in text


def test_reviewed_photo_area_is_painted_into_the_saved_pixels(tmp_path):
    path = tmp_path / "synthetic.png"
    image = Image.new("RGB", (400, 300), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 40, 150, 90), fill="red")
    draw.rectangle((235, 115, 350, 165), fill="blue")
    image.save(path)
    output = tmp_path / "copy.pdf"
    redact.redact_scan(path, output, redact.Rules([], []), areas={0: [(0.09, 0.12, 0.39, 0.32)]})
    with pymupdf.open(output) as doc:
        pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(200 / 72, 200 / 72))
    assert max(pix.pixel(100, 60)) < 20
    assert pix.pixel(290, 140)[2] > 220


@pytest.mark.parametrize("mixed", [False, True])
def test_review_can_preview_and_redact_a_scanned_pdf(tmp_path, mixed):
    from ytax_paperwork.words import read_pages

    original = tmp_path / "originals" / "scan.pdf"
    original.parent.mkdir()
    with pymupdf.open() as source, pymupdf.open() as document:
        text = source.new_page(width=612, height=792)
        text.insert_text((40, 80), "Taxpayer TIN: 900-28-0013", fontsize=18)
        text.insert_text((40, 120), "Prepared for Casey Example", fontsize=18)
        text.insert_text((40, 160), "Wages 51,200.00", fontsize=18)
        if mixed:
            document.new_page().insert_text((40, 60), "Keep this selectable cover page")
        scan = document.new_page(width=612, height=792)
        scan.insert_image(scan.rect, pixmap=text.get_pixmap(dpi=200))
        document.save(original)
    index = int(mixed)
    assert detection.preview(original, index).startswith(b"\x89PNG")
    review_data = detect(tmp_path)
    [item] = review_data[original.name]["items"]
    assert (item["page"], item["value"], item["review"]) == (index, "900-28-0013", True)
    review.decide(review_data, [item["id"]], "hide")
    [result] = redact.redact_folder(tmp_path, redact.Rules(["Casey Example"], []), reviewed=review_data)["files"]
    assert result["status"] == "written", result
    copy = tmp_path / "redacted" / result["output"]
    text = " ".join(word.text for word in read_pages(copy, ocr="always")[index].words)
    assert "900-28-0013" not in text and "Casey Example" not in text and "51,200.00" in text
    if mixed:
        with pymupdf.open(copy) as document:
            assert "Keep this selectable cover page" in document[0].get_text()


@pytest.mark.parametrize("caption,inline", [
    ("Taxpayer ID:", True),
    ("Taxpayer ID #", False),
    ("Employee identification:", True),
])
def test_tax_id_captions_without_number_or_no_find_undashed_ids(tmp_path, caption, inline):
    original = tmp_path / "id.pdf"
    if inline:
        lines = [(40, 60, f"{caption} 900280013")]
    else:
        lines = [(40, 60, caption), (40, 78, "900280013")]
    pdf(original, lines)
    [item] = detection.scan(original)
    assert item.kind == "Tax ID" and item.value == "900280013" and item.boxes


def test_child_names_and_birth_dates_are_removed_and_care_amounts_survive(tmp_path):
    original = tmp_path / "care_provider.pdf"
    pdf(original, [
        (40, 60, "Care provided by child"),
        (40, 80, "Skylar Barker (born 2015-07-04) - full-day program"), (390, 80, "1,300.00"),
        (40, 100, "Kaylee Barker (born 01/23/2016) - full-day program"), (390, 100, "520.00"),
        (40, 140, "Statement date 2025-12-01"),
    ])
    found = detection.scan(original)
    assert {(item.kind, item.value) for item in found} == {
        ("Name", "Skylar Barker"), ("Date of birth", "2015-07-04"),
        ("Name", "Kaylee Barker"), ("Date of birth", "01/23/2016"),
    }
    output = tmp_path / "copy.pdf"
    redact.redact_pdf(original, output, redact.Rules([], []), areas={0: [b for item in found for b in item.boxes]})
    with pymupdf.open(output) as doc:
        text = doc[0].get_text()
    assert all(item.value not in text for item in found)
    assert all(v in text for v in ("1,300.00", "520.00", "Statement date 2025-12-01"))


def test_account_number_with_unrecognized_format_needs_manual_review(tmp_path):
    original = tmp_path / "originals" / "statement.pdf"
    original.parent.mkdir()
    pdf(original, [(40, 60, "Account number"), (40, 78, "12/34-5678.9"), (260, 78, "451.25")])
    review_data = detect(tmp_path)
    [item] = review_data[original.name]["items"]
    assert item["kind"] == "Account number" and item["review"] and not item["boxes"]
    [result] = redact.redact_folder(tmp_path, redact.Rules([], []), reviewed=review_data)["files"]
    assert result["status"] == "not written"
    with pymupdf.open(original) as doc:
        box = detection.relative(doc[0].search_for("12/34-5678.9")[0], doc[0].rect.width, doc[0].rect.height)
    review.mark(review_data, original.name, 0, box, item["id"])
    [result] = redact.redact_folder(tmp_path, redact.Rules([], []), reviewed=review_data)["files"]
    assert result["status"] == "written", result
    with pymupdf.open(tmp_path / "redacted" / result["output"]) as doc:
        text = doc[0].get_text()
    assert "12/34-5678.9" not in text and "451.25" in text


def test_blank_account_number_box_does_not_request_review(tmp_path):
    original = tmp_path / "statement.pdf"
    pdf(original, [(40, 60, "Account number (see instructions)"),
                   (350, 60, "Interest income"), (350, 78, "451.25")])
    assert not [item for item in detection.scan(original) if item.kind == "Account number"]


@pytest.mark.parametrize("text", [
    "Sora Nakamura, born 03/15/2019",
    "Sora Nakamura (born March 15, 2019)",
])
def test_birth_date_and_name_are_found_in_prose(tmp_path, text):
    original = tmp_path / "care.pdf"
    pdf(original, [(40, 60, text), (345, 60, "4,970.00"), (40, 100, "Invoice date March 15, 2019")])
    found = detection.scan(original)
    assert {(item.kind, item.value) for item in found} == {
        ("Name", "Sora Nakamura"), ("Date of birth", text.split("born ")[1].rstrip(")")),
    }
    assert all(item.boxes for item in found)


@pytest.mark.parametrize("gap", [True, False])
def test_name_and_date_of_birth_table_redacts_both_columns(tmp_path, gap):
    original = tmp_path / "table.pdf"
    if gap:
        lines = [(40, 60, "Name"), (210, 60, "Date of birth"),
                 (40, 80, "Sora Nakamura"), (210, 80, "03/15/2019"),
                 (40, 100, "Theo Nakamura"), (210, 100, "August 4, 2022")]
    else:
        lines = [(40, 60, "Name   Date of birth"),
                 (40, 80, "Sora Nakamura   03/15/2019"),
                 (40, 100, "Theo Nakamura   August 4, 2022")]
    pdf(original, [*lines, (360, 60, "Total"), (360, 80, "4,970.00"), (360, 100, "6,830.00"),
                    (40, 160, "Invoice March 15, 2019")])
    found = detection.scan(original)
    assert {(item.kind, item.value) for item in found} == {
        ("Name", "Sora Nakamura"), ("Name", "Theo Nakamura"),
        ("Date of birth", "03/15/2019"), ("Date of birth", "August 4, 2022"),
    }
    output = tmp_path / "copy.pdf"
    redact.redact_pdf(original, output, redact.Rules([], []), areas={0: [b for item in found for b in item.boxes]})
    with pymupdf.open(output) as doc:
        text = doc[0].get_text()
    assert all(item.value not in text for item in found)
    assert all(value in text for value in ("4,970.00", "6,830.00", "Invoice March 15, 2019"))


def test_birth_date_heading_accepts_a_named_date_with_trailing_text(tmp_path):
    original = tmp_path / "birth-date.pdf"
    pdf(original, [(40, 60, "Date of birth: March 15, 2019 (verified)")])
    [item] = detection.scan(original)
    assert (item.kind, item.value, item.review) == ("Date of birth", "March 15, 2019", False)


def test_abbreviated_social_security_caption_and_school_id(tmp_path):
    original = tmp_path / "student.pdf"
    pdf(original, [(40, 60, "Soc. sec. no. 900280013"),
                   (40, 100, "Student ID 12345678"), (40, 140, "Student's ID 123456789"),
                   (40, 180, "Student's TIN: 900-28-0013")])
    found = detection.scan(original)
    assert {(item.kind, item.value) for item in found} == {
        ("Tax ID", "900280013"), ("Tax ID", "900-28-0013"),
    }
    assert all(item.boxes for item in found)


def test_reviewed_copies_keep_safe_names_and_hide_reviewed_text_in_paths(tmp_path):
    originals = tmp_path / "originals"
    subfolder = originals / "Jordan Sample"
    subfolder.mkdir(parents=True)
    for path in (subfolder / "Jordan Sample W-2.pdf", originals / "2025 1099-INT.pdf"):
        pdf(path, [(40, 60, "Taxpayer name: Jordan Sample")])
    review.save(tmp_path, detect(tmp_path))
    loaded = review.load(tmp_path)
    assert all("value" not in i for entry in loaded.values() for i in entry["items"])
    report = redact.redact_folder(tmp_path, redact.Rules([], []), reviewed=loaded)
    assert {item["output"] for item in report["files"]} == {
        "REDACTED/REDACTED W-2.pdf", "2025 1099-INT.pdf",
    }
