# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""The steps record, line by line: what a step may hold, and what never reaches the file."""
from __future__ import annotations

import json

from ytax_paperwork.page import steps


def test_a_page_error_keeps_its_words_without_digits():
    line = steps.clean({"do": "page error", "msg": "TypeError at row 12: 321.09", "at": "Jordan Sample"})
    assert line == {"do": "page error", "msg": "TypeError at row ##: ###.##"}
    assert steps.clean({"do": "click", "n": True, "chars": -1, "tab": 3}) == {"do": "click", "tab": 3}
    assert steps.clean(["click"]) is None


def test_a_reason_never_carries_a_file_name_or_a_figure():
    assert steps.reason("redacted/Jordan W-2.pdf is a file ytax-paperwork did not write") == (
        "a file in redacted that ytax-paperwork did not write")
    assert steps.reason("page 2 has no text layer") == "page # has no text layer"
    assert steps.reason(None) == ""


def test_a_markdown_run_and_an_unfinished_job_are_counted():
    runs = {"runs": [{"source": "redacted", "files": [{"file": "a", "md": "a.md"}, {"file": "b", "error": "x"}],
                      "no_copy": ["c"]}]}
    line = steps.job_line("markdown", "done", [], [], runs)
    assert line["runs"] == [{"source": "redacted", "written": 1, "not": 1, "no_copy": 1}]
    assert "runs" not in steps.job_line("markdown", "done", [], [], None)
    assert steps.job_line("make", "stopped", [], [{"status": "written"}], None) == {
        "do": "job ended", "what": "make", "status": "stopped"}


def test_a_step_that_cannot_be_kept_never_stops_the_page(tmp_path):
    record = steps.Steps()
    assert record.add(tmp_path / "no such folder", [{"do": "click", "at": "#suggest"}]) == 1


def test_the_report_holds_every_step_kept_and_skips_a_broken_line(tmp_path):
    assert json.loads(steps.report(tmp_path, "0.1").read_text(encoding="utf-8"))["steps"] == []
    (tmp_path / "ytax-intake-steps.jsonl").write_text('{"do": "page opened"}\n', encoding="utf-8")
    (tmp_path / steps.STEPS).write_text('{"do": "click"}\nnot json\n', encoding="utf-8")
    data = json.loads(steps.report(tmp_path, "0.1").read_text(encoding="utf-8"))
    assert (data["version"], data["steps"]) == ("0.1", [{"do": "page opened"}, {"do": "click"}])


def test_pictures_left_in_a_copy_are_counted_never_placed():
    report = [{"status": "written", "pictures_left": [{"page": 551, "part": "bottom centre", "blank": True},
                                                      {"page": 641, "part": "bottom centre", "blank": False}]},
              {"status": "written"}]
    line = steps.job_line("make", "done", [], report, None)
    assert line["pictures_left"] == {"blank": 1, "showing": 1}
    assert "551" not in json.dumps(line)
    assert "pictures_left" not in steps.job_line("make", "done", [], [{"status": "written"}], None)
