# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Markdown of a working folder's redacted copies (or originals), from the page or `ytax-paperwork
markdown`; an original with no copy is never read in its place. Synthetic documents only."""
from __future__ import annotations

import json

import pytest

from ytax_paperwork import cli, redact
from ytax_paperwork.markdown import markdown_folder, markdown_folders
from ytax_paperwork.redact import Rules, redact_folder

from test_redact import make_pdf


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "originals" / "1099").mkdir(parents=True)
    make_pdf(tmp_path / "originals" / "1099" / "w2.pdf")
    make_pdf(tmp_path / "originals" / "other.pdf", [(40, 60, "Nothing to hide here 12.00")])
    redact_folder(tmp_path, Rules(["Casey Example"], [r"\d{3}-\d{2}-\d{4}"]))
    return tmp_path


def test_the_copies_markdown_keeps_each_place_and_reads_an_original_copied_over(folder):
    out = markdown_folder(folder, "redacted")
    assert out["out"] == "redacted-md"
    # no rule matched other.pdf: it is copied over unchanged, and read like every copy
    assert out["files"] == [{"file": "1099/w2.pdf", "md": "1099/w2.md"}, {"file": "other.pdf", "md": "other.md"}]
    assert out["no_copy"] == []
    text = (folder / "redacted-md" / "1099" / "w2.md").read_text(encoding="utf-8")
    assert "51,200.00" in text and "Casey" not in text and "900-11-2222" not in text
    assert not list((folder / "redacted").rglob("*.md"))


def test_an_original_with_nothing_in_redacted_is_named_and_never_read(folder):
    report = json.loads((folder / redact.REPORT_NAME).read_text(encoding="utf-8"))
    other = next(f for f in report["files"] if f["original"] == "other.pdf")
    (folder / "redacted" / other["output"]).unlink()
    other.update(status="not written", reason="a rule still matches after redaction")
    (folder / redact.REPORT_NAME).write_text(json.dumps(report), encoding="utf-8")
    out = markdown_folder(folder, "redacted")
    assert out["no_copy"] == ["other.pdf"] and not (folder / "redacted-md" / "other.md").exists()


def test_the_originals_markdown_goes_into_originals_md(folder):
    out = markdown_folder(folder, "originals")
    assert (out["out"], out["no_copy"]) == ("originals-md", [])
    assert [f["md"] for f in out["files"]] == ["1099/w2.md", "other.md"]
    assert "Casey Example" in (folder / "originals-md" / "1099" / "w2.md").read_text(encoding="utf-8")


def test_the_command_prints_one_json_answer(folder, capsys):
    assert cli.main(["markdown", "--folder", str(folder), "--progress"]) == 0
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert lines[0] == {"progress": {"done": 0, "of": 2, "file": "1099/w2.pdf"}}
    assert lines[-1]["files"][0] == {"file": "1099/w2.pdf", "md": "1099/w2.md"}


def test_no_arguments_opens_the_page(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "page", lambda argv: seen.append(argv) or 0)
    assert cli.main([]) == 0 and seen == [[]]


def test_a_run_stopped_part_way_still_knows_every_copy_it_wrote(tmp_path):
    (tmp_path / "originals").mkdir()
    for n in range(3):
        make_pdf(tmp_path / "originals" / f"w2-{n}.pdf")
    rules = Rules(["Casey Example"], [])
    redact_folder(tmp_path, rules)

    def stop_at_second(done, of, name):
        if done == 1:
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        redact_folder(tmp_path, rules, on_file=stop_at_second)
    files = redact.read_report(tmp_path)["files"]
    assert sorted(f["original"] for f in files) == ["w2-0.pdf", "w2-1.pdf", "w2-2.pdf"]
    # so the next run replaces all three, never taking one for a file the person put there
    assert all(f["status"] == "written" for f in redact_folder(tmp_path, rules)["files"])


def test_both_in_one_run_count_their_files_together(folder):
    seen = []
    out = markdown_folders(folder, ["redacted", "originals"], on_file=lambda d, o, n: seen.append((d, o, n)))
    assert [r["out"] for r in out["runs"]] == ["redacted-md", "originals-md"]
    assert seen == [(0, 4, "1099/w2.pdf"), (1, 4, "other.pdf"), (2, 4, "1099/w2.pdf"), (3, 4, "other.pdf")]
    with pytest.raises(ValueError):
        markdown_folders(folder, [])


def test_the_command_makes_both(folder, capsys):
    assert cli.main(["markdown", "--folder", str(folder), "--from", "both"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [r["source"] for r in out["runs"]] == ["redacted", "originals"]


def test_nothing_to_read_and_a_file_not_read_are_said(tmp_path, monkeypatch):
    from ytax_paperwork import markdown, words
    assert markdown_folder(tmp_path)["files"] == []                 # no redacted folder yet
    with pytest.raises(ValueError, match="source must be one of"):
        markdown_folder(tmp_path, "elsewhere")
    (tmp_path / "originals").mkdir()
    make_pdf(tmp_path / "originals" / "a.pdf")
    make_pdf(tmp_path / "originals" / "b.pdf")
    read = iter([words.OcrUnavailable("not installed"), KeyError("Casey Example")])

    def failing(path, **kw):
        raise next(read)
    monkeypatch.setattr(markdown, "iter_pages", failing)
    files = markdown_folder(tmp_path, "originals")["files"]
    assert files == [{"file": "a.pdf", "error": "OCR is not available in this ytax-paperwork"},
                     {"file": "b.pdf", "error": "it could not be read (KeyError)"}]
