# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""A folder whose name has letters outside Windows' code page. Every value here is made up."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pymupdf

from ytax_paperwork.page import folder_picker

ROOT = Path(__file__).resolve().parents[1]
ODD = "Erkl\u00e4rung \u65e5\u672c"


def test_a_name_the_output_cannot_hold_does_not_end_the_work(tmp_path):
    files = []
    for name in ("one.pdf", "two.pdf"):
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 72), "Interest income 321.09")
        doc.save(tmp_path / name)
        files.append(str(tmp_path / name))
    out = tmp_path / ODD
    env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONUTF8="0",
               PYTHONPATH=os.pathsep.join([str(ROOT / "src"), os.environ.get("PYTHONPATH", "")]))
    done = subprocess.run([sys.executable, "-c", "import sys; from ytax_paperwork.cli import main; sys.exit(main())",
                           *files, "--out", str(out), "--ocr", "never"], env=env, capture_output=True)
    assert done.returncode == 0, done.stderr.decode("cp1252")
    assert sorted(p.name for p in out.iterdir()) == ["one.md", "two.md"]


def test_the_picker_writes_what_the_page_reads(monkeypatch):
    assert "[System.Text.Encoding]::UTF8.GetBytes([YtaxPicker]::Pick(" in folder_picker._SCRIPT
    given = {}

    def ran(command, **kw):
        given.update(kw)
        return subprocess.CompletedProcess(command, 0, stdout=f"C:\\{ODD}", stderr="")
    monkeypatch.setattr(folder_picker, "_command", lambda start: ["x"])
    monkeypatch.setattr(folder_picker.subprocess, "run", ran)
    assert folder_picker._run("", "title", False) == f"C:\\{ODD}"
    assert given["encoding"] == "utf-8"


def test_the_package_asks_for_utf8_mode_in_the_words_pyinstaller_reads():
    spec = (ROOT / "windows" / "ytax-paperwork.spec").read_text(encoding="utf-8")
    assert re.findall(r'\("X ([^"]+)", None, "OPTION"\)', spec) == ["utf8=1"]


def test_the_window_program_has_no_output_to_set(monkeypatch):
    """ytax-paperwork-gui.exe has no console: its output is None."""
    from ytax_paperwork import cli
    monkeypatch.setattr(cli, "page", lambda argv: 0)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    assert cli.main([]) == 0
