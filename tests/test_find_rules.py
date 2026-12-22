# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Find private information follows the selected rules on synthetic documents."""

import json

import pytest

from ytax_paperwork import cli, library, review

from test_detection import pdf


def find(folder, **rules):
    (folder / "pii-rules.json").write_text(json.dumps({"configured": True, **rules}), encoding="utf-8")
    return review.find(folder, {}, lambda *_: None, lambda *_: None)


def test_only_own_strings_and_their_variants_are_found(tmp_path):
    original = tmp_path / "originals" / "synthetic.pdf"
    original.parent.mkdir()
    pdf(original, [(40, 60, "Name: Jordan Sample"), (40, 90, "17 Example Lane, Anytown, NY 10001"),
                   (40, 135, "Name: market"), (40, 175, "Flag Casey Example"), (40, 201, "Example, Casey")])
    items = find(tmp_path, literals=["Casey Example"])[original.name]["items"]
    assert {(i["kind"], i["value"]) for i in items} == {
        ("String", "Casey Example"), ("String", "Example, Casey"),
    }


def test_name_label_requires_a_person_field_and_accepts_names_with_ordinary_words(tmp_path):
    original = tmp_path / "originals" / "synthetic.pdf"
    original.parent.mkdir()
    pdf(original, [(40, 60, "Name: Jordan Sample"), (40, 105, "Name: market"),
                   (40, 135, "Name: example.com"), (40, 170, "Name: www"),
                   (40, 210, "Name: Person42"), (40, 245, "market and example.com"),
                   (40, 280, "Routing number: 900280013"),
                   (40, 328, "Name: FULLY Paid"), (40, 351, "Employee name: Taylor Market"),
                   (40, 373, "Employee name: example.com"),
                   (40, 380, "Market fund name"), (40, 397, "Sample Holdings"),
                   (40, 445, "Borrower full legal name"), (40, 463, "Casey Example"),
                   (40, 512, "PROVIDER (name, address)"), (40, 531, "Mrs Doubtfire")])
    items = find(tmp_path, labels=["Name"])[original.name]["items"]
    assert {(i["kind"], i["value"]) for i in items} == {
        ("Name", "Taylor Market"), ("Name", "Casey Example"), ("Name", "Mrs Doubtfire"),
    }


def test_builtin_and_custom_patterns_only_find_their_matches(tmp_path):
    original = tmp_path / "originals" / "synthetic.pdf"
    original.parent.mkdir()
    pdf(original, [(40, 60, "Send to person@example.com"), (40, 105, "Key TEST-42"),
                   (40, 150, "Taxpayer TIN: 900-28-0013"), (40, 220, "Name: Jordan Sample")])
    email = next(p["regex"] for p in library.PATTERNS if p["id"] == "email")
    items = find(tmp_path, patterns=[email, r"TEST-\d+"])[original.name]["items"]
    assert {(i["kind"], i["value"]) for i in items} == {
        ("Email", "person@example.com"), ("Pattern", "TEST-42"),
    }
    assert not find(tmp_path)[original.name]["items"]


def test_legacy_finding_does_not_seed_repeats_in_another_file(tmp_path):
    originals = tmp_path / "originals"
    originals.mkdir()
    pdf(originals / "first.pdf", [(40, 60, "Member alias: Casey Example")])
    pdf(originals / "second.pdf", [(40, 60, "Prepared for Casey Example")])
    files = find(tmp_path, labels=["Member alias"])
    assert [i["value"] for i in files["first.pdf"]["items"]] == ["Casey Example"]
    assert not files["second.pdf"]["items"]


@pytest.mark.parametrize(("pattern_id", "kind"), [
    ("ssn", "Tax ID"),
    ("ssn-masked", "Tax ID"),
    ("ein", "Tax ID"),
    ("nine-digits", "Tax ID"),
    ("email", "Email"),
    ("telephone", "Telephone"),
    ("masked-account", "Account number"),
])
def test_selected_builtin_patterns_keep_their_finding_kind(tmp_path, pattern_id, kind):
    pattern = next(p for p in library.PATTERNS if p["id"] == pattern_id)
    original = tmp_path / "originals" / "synthetic.pdf"
    original.parent.mkdir()
    pdf(original, [(40, 60, pattern["example"])])
    [item] = find(tmp_path, patterns=[pattern["regex"]])[original.name]["items"]
    assert item["kind"] == kind and item["value"] == pattern["example"] and item["boxes"]


def test_cli_occurrences_use_the_folder_rules(tmp_path, capsys):
    original = tmp_path / "originals" / "synthetic.pdf"
    original.parent.mkdir()
    pdf(original, [(40, 60, "Employee name: Jordan Sample"), (40, 100, "Send to person@example.com"),
                   (40, 150, "Casey Example"), (40, 180, "Example, Casey")])
    args = ["--folder", str(tmp_path), "--ocr", "never", "--occurrences"]
    assert cli.find(args) == 0
    assert json.loads(capsys.readouterr().out) == {"occurrences": [], "not_read": []}

    (tmp_path / "pii-rules.json").write_text(json.dumps({"configured": True, "literals": ["Casey Example"]}))
    assert cli.find(args) == 0
    found = json.loads(capsys.readouterr().out)
    assert {(i["file"], i["kind"], i["value"]) for i in found["occurrences"]} == {
        (original.name, "String", "Casey Example"), (original.name, "String", "Example, Casey"),
    }
    assert all(i["boxes"] for i in found["occurrences"]) and found["not_read"] == []

    (tmp_path / "pii-rules.json").write_text('{"configured":true,"patterns":["["]}')
    assert cli.find(args) == 2
    assert "pii-rules.json cannot be used" in json.loads(capsys.readouterr().out)["error"]


def test_cli_suggestions_use_only_selected_labels_and_patterns(tmp_path, capsys):
    original = tmp_path / "originals" / "synthetic.pdf"
    original.parent.mkdir()
    pdf(original, [
        (40, 60, "Employee's name: Jordan Sample"),
        (40, 140, "Payer's name: Anytown Holdings"),
        (40, 210, "900-28-0013"),
    ])
    args = ["suggest", "--folder", str(tmp_path), "--ocr", "never"]
    assert cli.main(args) == 0
    empty = json.loads(capsys.readouterr().out)
    assert empty["suggestions"] == [] and empty["note"] == "Tick a label or a pattern first."

    for selection, expected in (
        ({"labels": ["Name"]}, "Jordan Sample"),
        ({"patterns": [next(p["regex"] for p in library.PATTERNS if p["id"] == "ssn")]}, "900-28-0013"),
    ):
        (tmp_path / "pii-rules.json").write_text(json.dumps({"configured": True, **selection}))
        assert cli.main(args) == 0
        [item] = json.loads(capsys.readouterr().out)["suggestions"]
        assert item["value"] == expected
