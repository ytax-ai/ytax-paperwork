# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""The command line: files one by one, or a whole folder with its subfolders, each transcription in
the same place under the output folder. Synthetic documents only."""
from __future__ import annotations

import sys
import threading
import time

from ytax_paperwork import cli

from test_redact import make_pdf


def test_a_folder_is_read_whole_and_keeps_its_subfolders(tmp_path):
    originals = tmp_path / "originals"
    (originals / "1099").mkdir(parents=True)
    (originals / ".hidden").mkdir()
    make_pdf(originals / "w2.pdf")
    make_pdf(originals / "1099" / "bank.pdf")
    make_pdf(originals / ".hidden" / "skip.pdf")
    (originals / "1099" / "notes.txt").write_text("not a document")
    assert cli.main([str(originals), "--ocr", "never"]) == 0
    written = sorted(p.relative_to(tmp_path / "originals-md").as_posix() for p in (tmp_path / "originals-md").rglob("*.md"))
    assert written == ["1099/bank.md", "w2.md"]


def test_files_one_by_one_go_where_they_always_went(tmp_path):
    make_pdf(tmp_path / "w2.pdf")
    assert cli.main([str(tmp_path / "w2.pdf"), "--ocr", "never"]) == 0
    assert (tmp_path / "transcribed" / "w2.md").is_file()


def test_find_and_redact_print_json_for_another_program(tmp_path, capsys):
    import json
    work = tmp_path / "work"
    (work / "originals").mkdir(parents=True)
    make_pdf(work / "originals" / "w2.pdf")
    assert cli.main(["redact", "--folder", str(work)]) == 2           # no rules yet
    assert "error" in json.loads(capsys.readouterr().out)
    (work / "pii-rules.json").write_text(json.dumps({"configured": True, "labels": ["Name"]}))
    assert cli.main(["find", "--folder", str(work), "--ocr", "never"]) == 0
    found = {s["value"]: s for s in json.loads(capsys.readouterr().out)["suggestions"]}
    assert "Casey Example" in found and found["Casey Example"]["files"]
    literals = list(found) + [v for s in found.values() for v in s["variants"]]
    (work / "pii-rules.json").write_text(json.dumps({"configured": True, "literals": literals,
                                                      "patterns": []}))
    assert cli.main(["redact", "--folder", str(work)]) == 0
    [done] = json.loads(capsys.readouterr().out)["files"]
    assert done["status"] == "written" and (work / "redacted" / done["output"]).is_file()


def test_progress_comes_a_line_per_file_and_a_file_not_read_is_named(tmp_path, capsys):
    import json
    work = tmp_path / "work"
    (work / "originals" / "1099").mkdir(parents=True)
    make_pdf(work / "originals" / "w2.pdf")
    make_pdf(work / "originals" / "1099" / "bank.pdf")
    (work / "originals" / "broken.pdf").write_bytes(b"%PDF-1.4 not really")
    (work / "pii-rules.json").write_text(json.dumps({"configured": True, "labels": ["Name"]}))
    assert cli.main(["find", "--folder", str(work), "--ocr", "never", "--progress"]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line["progress"]["file"] for line in lines[:-1]] == ["1099/bank.pdf", "broken.pdf", "w2.pdf"]
    assert [line["progress"]["done"] for line in lines[:-1]] == [0, 1, 2]
    assert lines[-1]["not_read"] == ["broken.pdf"]
    assert "1099/bank.pdf" in lines[-1]["suggestions"][0]["files"]
    (work / "pii-rules.json").write_text(json.dumps({"configured": True, "literals": ["Casey Example"],
                                                      "patterns": []}))
    assert cli.main(["redact", "--folder", str(work), "--progress"]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line["progress"]["of"] for line in lines[:-1]] == [3, 3, 3]
    assert len(lines[-1]["files"]) == 3


def test_transcribe_writes_each_file_by_its_place_and_answers_in_json(tmp_path, capsys):
    import json
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    make_pdf(tmp_path / "a" / "w2.pdf")
    make_pdf(tmp_path / "b" / "w2.pdf")                  # the same name in another folder
    (tmp_path / "broken.pdf").write_bytes(b"not a pdf")
    out = tmp_path / "out"
    assert cli.main(["transcribe", "--out", str(out), "--ocr", "never", "--progress",
                     str(tmp_path / "a" / "w2.pdf"), str(tmp_path / "b" / "w2.pdf"),
                     str(tmp_path / "broken.pdf")]) == 0
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert [x["progress"]["done"] for x in lines[:-1]] == [0, 1, 2]
    files = lines[-1]["files"]
    assert [f.get("md") for f in files] == ["0.md", "1.md", None]
    assert files[2]["error"].startswith("it could not be read")
    assert "Casey Example" in (out / "0.md").read_text(encoding="utf-8")
    assert (out / "1.md").is_file() and not (out / "2.md").exists()


def _no_ocr(monkeypatch):
    from ytax_paperwork import words

    def unavailable():
        raise words.OcrUnavailable("OCR is not installed here")
    monkeypatch.setattr(words, "_engine", unavailable)


def test_a_file_not_read_is_said_and_the_run_says_it_failed(tmp_path, monkeypatch, capsys):
    from PIL import Image
    _no_ocr(monkeypatch)
    (tmp_path / "notes.txt").write_text("not a document")
    Image.new("RGB", (200, 100), "white").save(tmp_path / "photo.png")
    make_pdf(tmp_path / "w2.pdf")
    assert cli.main([str(tmp_path / "notes.txt"), str(tmp_path / "photo.png"), str(tmp_path / "w2.pdf"),
                     "--out", str(tmp_path / "md")]) == 1
    said = capsys.readouterr()
    assert "notes.txt: not a PDF or an image; skipped" in said.err and "photo.png: OCR" in said.err
    assert "w2.pdf ->" in said.out and (tmp_path / "md" / "w2.md").is_file()


def test_transcribe_names_each_file_it_could_not_read(tmp_path, monkeypatch, capsys):
    import json
    from PIL import Image
    _no_ocr(monkeypatch)
    Image.new("RGB", (200, 100), "white").save(tmp_path / "photo.png")
    (tmp_path / "broken.pdf").write_bytes(b"not a pdf at all")
    assert cli.main(["transcribe", str(tmp_path / "photo.png"), str(tmp_path / "broken.pdf"),
                     "--out", str(tmp_path / "md"), "--ocr", "never"]) == 0
    files = json.loads(capsys.readouterr().out)["files"]
    assert files[0]["error"] == "OCR is not available in this ytax-paperwork"
    assert files[1]["error"].startswith("it could not be read (")


def test_the_page_command_serves_until_stopped(monkeypatch, capsys):
    from ytax_paperwork.page import server as page_server
    opened, closed = [], []

    class Server:
        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            closed.append(True)
    monkeypatch.setattr(page_server, "make_server", lambda folder, port: (Server(), "http://127.0.0.1:1/?t=x", "x"))
    monkeypatch.setattr("webbrowser.open", opened.append)
    monkeypatch.setattr(sys, "platform", "win32")
    assert cli.main(["page"]) == 0
    assert opened == ["http://127.0.0.1:1/?t=x"] and closed == [True]
    assert "Ctrl+C" in capsys.readouterr().out
    assert cli.main(["page", "--no-browser"]) == 0 and len(opened) == 1


def test_on_linux_the_page_does_not_wait_for_the_browser(monkeypatch):
    """Python waits for a browser that BROWSER names and it does not know: the page serves meanwhile.
    With no desktop none is opened."""
    ends, opened = threading.Event(), []
    monkeypatch.setattr(sys, "platform", "linux")

    class Browser:
        def __init__(self, name):
            self.name = name

        def open(self, url):
            opened.append(url)
            ends.wait(20)
    for name in ("BROWSER", "DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(name, raising=False)
    cli._open_browser("http://127.0.0.1:1/")
    assert opened == []
    monkeypatch.setenv("BROWSER", "lynx")
    monkeypatch.setattr("webbrowser.get", lambda: Browser("/usr/bin/lynx"))
    cli._open_browser("http://127.0.0.1:1/")
    assert opened == []                 # a text browser would take over the terminal
    monkeypatch.setattr("webbrowser.get", lambda: Browser("brave"))
    began = time.monotonic()
    cli._open_browser("http://127.0.0.1:1/")
    assert time.monotonic() - began < 5
    ends.set()
    while not opened and time.monotonic() - began < 5:
        time.sleep(0.01)
    assert opened == ["http://127.0.0.1:1/"]


def test_python_dash_m_runs_the_command_line(monkeypatch, capsys):
    import runpy
    import pytest
    monkeypatch.setattr(cli.sys, "argv", ["ytax-paperwork", "--version"])
    with pytest.raises(SystemExit) as done:
        runpy.run_module("ytax_paperwork", run_name="__main__")
    assert done.value.code == 0 and "ytax-paperwork" in capsys.readouterr().out


def test_gui_gives_a_windowless_run_somewhere_to_write(monkeypatch):
    seen, left = [], []
    monkeypatch.setattr(cli, "page", lambda argv: seen.append(argv) or 0)
    monkeypatch.setattr(cli, "_leave", left.append)          # the process itself ends there
    monkeypatch.setattr(cli.sys, "argv", ["ytax-paperwork-gui", "--folder", "x"])
    monkeypatch.setattr(cli.sys, "stdout", None)
    monkeypatch.setattr(cli.sys, "stderr", None)
    assert cli.gui() == 0 and seen == [["--close-when-left", "--folder", "x"]] and left == [0]
    assert cli.sys.stdout is not None and cli.sys.stderr is not None
    cli.sys.stdout.close()
    cli.sys.stderr.close()


def test_the_page_command_can_end_once_the_page_is_closed(monkeypatch, capsys):
    from ytax_paperwork.page import server as page_server
    watched = []

    class Server:
        state = page_server.State(None)

        def serve_forever(self):
            pass

        def server_close(self):
            pass
    monkeypatch.setattr(page_server, "make_server", lambda folder, port: (Server(), "http://127.0.0.1:1/", "x"))
    monkeypatch.setattr(page_server, "close_when_left", watched.append)
    assert cli.main(["page", "--close-when-left", "--no-browser"]) == 0
    assert len(watched) == 1 and "Ctrl+C" not in capsys.readouterr().out
    assert [x["do"] for x in Server.state.steps.held] == ["page closed"]    # the record says it ended


def test_the_command_line_module_runs_as_a_program(monkeypatch, capsys):
    import runpy
    import warnings
    import pytest
    monkeypatch.setattr(cli.sys, "argv", ["ytax-paperwork", "--version"])
    with warnings.catch_warnings(), pytest.raises(SystemExit):
        warnings.simplefilter("ignore", RuntimeWarning)              # already imported: expected
        runpy.run_module("ytax_paperwork.cli", run_name="__main__")
    assert "ytax-paperwork" in capsys.readouterr().out


def test_gui_with_a_console_keeps_it(monkeypatch):
    import io
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(cli, "page", lambda argv: 0)
    monkeypatch.setattr(cli, "_leave", lambda code: None)
    monkeypatch.setattr(cli.sys, "argv", ["ytax-paperwork-gui"])
    monkeypatch.setattr(cli.sys, "stdout", out)
    monkeypatch.setattr(cli.sys, "stderr", err)
    assert cli.gui() == 0 and cli.sys.stdout is out and cli.sys.stderr is err


def test_leaving_flushes_what_it_can_and_ends_the_process(monkeypatch):
    class Broken:
        def flush(self):
            raise OSError("the console is gone")
    ended = []
    monkeypatch.setattr(cli.sys, "stdout", Broken())
    monkeypatch.setattr(cli.sys, "stderr", None)          # no console at all (the windowed program)
    monkeypatch.setattr("os._exit", ended.append)
    cli._leave(3)
    assert ended == [3]
