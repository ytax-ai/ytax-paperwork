# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Reading a scan sends nothing: the OCR runtime (onnxruntime) reports to its maker by default, and
its switch is read once, when it is first loaded (seen 2026-12-21).

The first two tests need no OCR: a stand-in onnxruntime says what the variable was when it was first
imported. The last loads the real models in a program of its own, whose sockets and folders are
watched (Linux). Synthetic pages only."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from ytax_paperwork import cli, words

ROOT = Path(__file__).resolve().parents[1]
# any of these makes the runtime quiet by itself, which would hide what is tested
QUIET = ("CI", "TF_BUILD", "GITHUB_ACTIONS", "GITLAB_CI", "CIRCLECI", "TRAVIS", "JENKINS_URL",
         "CODEBUILD_BUILD_ID", "BUILDKITE", "TEAMCITY_VERSION", "APPVEYOR", "BITBUCKET_BUILD_NUMBER",
         "SYSTEM_TEAMFOUNDATIONCOLLECTIONURI", "ORT_RUNNING_UNIT_TESTS", "ORT_DISABLE_TELEMETRY")
ONNXRUNTIME = """import os
print("AT IMPORT", os.environ.get("ORT_DISABLE_TELEMETRY"), flush=True)
def disable_telemetry_events(): print("EVENTS OFF", flush=True)
"""
RAPIDOCR = """import onnxruntime
class RapidOCR: pass
"""
DOWNLOAD = "class DownloadFile: pass\n"
FIRST_USE = "lambda *a: __import__('onnxruntime') and 0"
ENTRIES = {
    "python -m ytax_paperwork": f"import ytax_paperwork.cli as c; c.main = {FIRST_USE}; "
                                "runpy.run_module('ytax_paperwork', run_name='__main__')",
    "the installed command": f"from ytax_paperwork.cli import main; ({FIRST_USE})()",
    "ytax-paperwork.exe": f"import ytax_paperwork.cli as c; c.main = {FIRST_USE}; "
                          "runpy.run_path(ROOT + '/windows/ytax_paperwork_main.py', run_name='__main__')",
    "ytax-paperwork-gui.exe": f"import ytax_paperwork.cli as c; c.gui = {FIRST_USE}; "
                              "sys.executable = 'ytax-paperwork-gui.exe'; "
                              "runpy.run_path(ROOT + '/windows/ytax_paperwork_main.py', run_name='__main__')",
    "the page": "import ytax_paperwork.page.server, onnxruntime",
}
WATCH = """
import json, os, sys, threading, time
seen, on = set(), True
def look():
    while on:
        mine = set()
        for f in os.listdir('/proc/self/fd'):
            try: to = os.readlink('/proc/self/fd/' + f)
            except OSError: continue
            if to.startswith('socket:['): mine.add(to[8:-1])
        for kind in ('tcp', 'tcp6', 'udp', 'udp6'):
            for line in open('/proc/net/' + kind).read().splitlines()[1:]:
                part = line.split()
                there = part[2].split(':')[0]
                if part[9] in mine and there.strip('0') and not there.endswith(('0100007F', '01000000')) \\
                        and not there.endswith('7F'):
                    seen.add(kind + ' ' + part[2])
        time.sleep(0.005)
watcher = threading.Thread(target=look, daemon=True); watcher.start()
from ytax_paperwork import cli
code = cli.main([sys.argv[1], '--ocr', 'always'])
time.sleep(int(sys.argv[2]))                    # it sends in batches: without the switch the first goes within this
on = False; watcher.join()
print(json.dumps({'code': code, 'outside': sorted(seen)}))
"""


def run(code, tmp_path, before, *args, stand_in=False, first=""):
    env = {k: v for k, v in os.environ.items() if k not in QUIET}
    env.update(HOME=str(tmp_path / "home"), XDG_CACHE_HOME=str(tmp_path / "home" / ".cache"),
               TMPDIR=str(tmp_path / "tmp"), PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(ROOT / "src"))
    for sub in ("home/.cache", "tmp", "stand-in"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    if stand_in:
        (tmp_path / "stand-in" / "onnxruntime.py").write_text(ONNXRUNTIME, encoding="utf-8")
        (tmp_path / "stand-in" / "rapidocr" / "utils").mkdir(parents=True)
        (tmp_path / "stand-in" / "rapidocr" / "__init__.py").write_text(RAPIDOCR, encoding="utf-8")
        (tmp_path / "stand-in" / "rapidocr" / "utils" / "download_file.py").write_text(DOWNLOAD, encoding="utf-8")
        env["PYTHONPATH"] = str(tmp_path / "stand-in") + os.pathsep + env["PYTHONPATH"]
    if first:
        env["PYTHONPATH"] = str(first) + os.pathsep + env["PYTHONPATH"]
    if before is not None:
        env["ORT_DISABLE_TELEMETRY"] = before
    return subprocess.run([sys.executable, "-W", "ignore", "-c", code, *args], capture_output=True, text=True,
                          env=env, timeout=170, cwd=tmp_path)


@pytest.mark.parametrize("before", [None, "0"])
@pytest.mark.parametrize("entry", ENTRIES)
def test_the_switch_is_set_before_the_runtime_is_first_loaded(tmp_path, entry, before):
    done = run(f"import runpy, sys; ROOT = {str(ROOT)!r}; {ENTRIES[entry]}", tmp_path, before, stand_in=True)
    assert "AT IMPORT 1" in done.stdout.splitlines(), done.stderr[-600:]


def test_the_module_that_loads_it_sets_it_again_and_turns_its_events_off(tmp_path):
    code = ("import os\nfrom ytax_paperwork import words\nos.environ['ORT_DISABLE_TELEMETRY'] = '0'\n"
            "words._engine()")
    done = run(code, tmp_path, "0", stand_in=True)
    assert done.stdout.splitlines() == ["AT IMPORT 1", "EVENTS OFF"], done.stderr[-600:]


REAL = pytest.mark.skipif(not (sys.platform.startswith("linux") and importlib.util.find_spec("rapidocr")),
                          reason="needs the OCR packages, on Linux")


def make_scan(tmp_path):
    import pymupdf

    from test_redact import make_pdf
    make_pdf(tmp_path / "typed.pdf")
    with pymupdf.open(tmp_path / "typed.pdf") as typed, pymupdf.open() as scan:
        scan.new_page(width=612, height=792).insert_image((0, 0, 612, 792), pixmap=typed[0].get_pixmap(dpi=200))
        scan.save(tmp_path / "scan.pdf")                          # a picture of the page: no text layer


# The empty HOME and temp folder are the solid signal: without the switch the runtime writes its
# store and its log there every time. A socket is seen only while it is open and first goes out some
# seconds in, and a lookup through a resolver on this computer is not seen at all.
@REAL
@pytest.mark.parametrize("before", [None, "0"])
def test_reading_a_scan_opens_no_outside_socket_and_leaves_no_log_or_store(tmp_path, before):
    make_scan(tmp_path)
    done = run(WATCH, tmp_path, before, str(tmp_path / "scan.pdf"), "20")
    assert done.returncode == 0, done.stderr[-600:]
    said = json.loads(done.stdout.splitlines()[-1])
    read = "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("transcribed/*.md"))
    assert said["code"] == 0 and "Casey" in read                  # the real models read it
    left = sorted(str(p.relative_to(tmp_path)) for sub in ("home", "tmp") for p in (tmp_path / sub).rglob("*")
                  if p.name != ".cache")
    assert (said["outside"], left) == ([], [])


@REAL
@pytest.mark.parametrize("damage", ["an empty models folder", "a changed model", "no settings file"])
def test_a_damaged_installation_says_so_and_connects_to_nothing(tmp_path, damage):
    make_scan(tmp_path)
    installed = Path(importlib.util.find_spec("rapidocr").origin).parent
    copy = tmp_path / "damaged" / "rapidocr"
    shutil.copytree(installed, copy, ignore=shutil.ignore_patterns("*.onnx", "__pycache__"))
    if damage == "a changed model":
        for model in (installed / "models").glob("*.onnx"):
            (copy / "models" / model.name).symlink_to(model)
        [text] = (copy / "models").glob("*rec*.onnx")
        data = text.read_bytes()
        text.unlink()
        text.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    if damage == "no settings file":
        (copy / "config.yaml").unlink()
    before = {p.name: p.stat().st_size for p in (copy / "models").iterdir()}
    done = run(WATCH, tmp_path, None, str(tmp_path / "scan.pdf"), "0", first=copy.parent)
    assert done.returncode == 0, done.stderr[-600:]
    said = json.loads(done.stdout.splitlines()[-1])
    assert said == {"code": 1, "outside": []} and f"scan.pdf: {words.DAMAGED}" in done.stderr
    assert {p.name: p.stat().st_size for p in (copy / "models").iterdir()} == before       # nothing fetched


def test_a_file_of_the_ocr_is_used_only_as_published(tmp_path):
    model = tmp_path / "model.onnx"
    model.write_bytes(b"made up")
    right = hashlib.sha256(b"made up").hexdigest()
    words._only_what_is_installed(SimpleNamespace(save_path=model, sha256=right))
    for path, sha256 in ((tmp_path / "missing.onnx", right), (model, "0" * 64), (model, None)):
        with pytest.raises(words.OcrDamaged, match="Install ytax-paperwork again"):
            words._only_what_is_installed(SimpleNamespace(save_path=path, sha256=sha256))


def test_settings_that_are_not_there_are_damage_too(monkeypatch):
    def gone():
        raise FileNotFoundError("config.yaml")
    onnxruntime = SimpleNamespace(disable_telemetry_events=lambda: None)
    rapidocr = ModuleType("rapidocr")
    rapidocr.RapidOCR, rapidocr.__path__ = gone, []
    utils = ModuleType("rapidocr.utils")
    utils.__path__ = []
    download = ModuleType("rapidocr.utils.download_file")
    download.DownloadFile = type("DownloadFile", (), {})
    for name, module in (("onnxruntime", onnxruntime), ("rapidocr", rapidocr), ("rapidocr.utils", utils),
                         ("rapidocr.utils.download_file", download)):
        monkeypatch.setitem(sys.modules, name, module)
    with pytest.raises(words.OcrDamaged):
        words._load_engine()


@pytest.fixture
def damaged(tmp_path, monkeypatch):
    """A working folder with a scan and a typed original, in an installation whose OCR is damaged."""
    make_scan(tmp_path)
    originals = tmp_path / "work" / "originals"
    originals.mkdir(parents=True)
    (tmp_path / "scan.pdf").rename(originals / "scan.pdf")
    (tmp_path / "typed.pdf").rename(originals / "typed.pdf")
    (tmp_path / "work" / "pii-rules.json").write_text(json.dumps({"configured": True, "labels": ["Name"]}))

    def engine():
        raise words.OcrDamaged(words.DAMAGED)
    monkeypatch.setattr(words, "_engine", engine)
    return tmp_path / "work"


@pytest.mark.parametrize("more", [[], ["--occurrences"]])
def test_find_says_it_and_never_calls_the_scan_unreadable(damaged, capsys, more):
    assert cli.main(["find", "--folder", str(damaged), *more]) == 2
    assert json.loads(capsys.readouterr().out) == {"error": words.DAMAGED}


def test_every_other_command_says_it_of_the_scan_and_still_does_the_typed_page(damaged, capsys):
    assert cli.main(["redact", "--folder", str(damaged)]) == 0
    files = {f["original"]: f for f in json.loads(capsys.readouterr().out)["files"]}
    assert files["scan.pdf"]["status"] == "not written" and files["scan.pdf"]["reason"] == words.DAMAGED
    assert files["typed.pdf"]["status"] == "written" and len(list((damaged / "redacted").glob("*.pdf"))) == 1
    assert cli.main(["markdown", "--folder", str(damaged), "--from", "originals"]) == 0
    files = {f["file"]: f for f in json.loads(capsys.readouterr().out)["files"]}
    assert files["scan.pdf"] == {"file": "scan.pdf", "error": words.DAMAGED} and "md" in files["typed.pdf"]
    scan = damaged / "originals" / "scan.pdf"
    assert cli.main(["transcribe", str(scan), "--out", str(damaged / "out")]) == 0
    assert json.loads(capsys.readouterr().out)["files"] == [{"file": str(scan), "error": words.DAMAGED}]


def test_a_picture_on_a_typed_page_is_not_taken_out_without_a_word(damaged, capsys):
    import pymupdf
    typed = damaged / "originals" / "typed.pdf"
    with pymupdf.open(damaged / "originals" / "scan.pdf") as scan, pymupdf.open(typed) as doc:
        doc[0].insert_image((300, 600, 500, 700), pixmap=scan[0].get_pixmap(dpi=40))
        doc.saveIncr()
    assert cli.main(["redact", "--folder", str(damaged)]) == 0
    files = {f["original"]: f for f in json.loads(capsys.readouterr().out)["files"]}
    assert files["typed.pdf"]["reason"] == words.DAMAGED and not list((damaged / "redacted").glob("*.pdf"))


def test_the_page_says_it_for_a_search_and_a_review(damaged):
    from ytax_paperwork import review
    from ytax_paperwork.page.server import State
    state = State(None)
    state.folder = damaged
    state.start("detect", lambda job: review.find(damaged, {}, lambda *a: None, lambda *a: None), lambda found: None)
    assert state.settle(60)
    assert (state.job.status, state.job.error) == ("failed", words.DAMAGED)
