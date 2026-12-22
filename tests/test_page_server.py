# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""The local page's server: only this page, with this run's token, on 127.0.0.1; the folder, the
rules, the suggestions and the copies through its API. Synthetic documents only."""
from __future__ import annotations

import http.client
import json
import threading
import time

import pytest

from ytax_paperwork.page.server import PAGE, make_server

from test_redact import make_pdf


@pytest.fixture
def page(tmp_path):
    server, url, token = make_server(tmp_path / "suggested")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host = url.split("/")[2]

    def request(method, path, body=None, headers=None, with_token=True):
        conn = http.client.HTTPConnection(host, timeout=60)
        h = {"Host": host}
        if with_token:
            h["X-Token"] = token
        if body is not None:
            h["Content-Type"] = "application/json"
            body = body if isinstance(body, bytes) else json.dumps(body)
        h.update(headers or {})
        conn.request(method, path, body=body, headers=h)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r.status, data

    yield request, token, tmp_path
    server.shutdown()
    server.server_close()


def test_only_this_page_with_its_token(page):
    request, token, _ = page
    assert request("GET", "/", with_token=False)[0] == 403
    status, body = request("GET", f"/?t={token}", with_token=False)
    assert status == 200 and b"ytax-paperwork" in body
    assert request("GET", "/api/state", with_token=False)[0] == 403
    assert request("GET", "/api/state", headers={"Host": "evil.example:80"})[0] == 403
    assert request("POST", "/api/folder", body={"path": "/tmp"}, with_token=False)[0] == 403


def test_review_preview_requires_token_and_unchanged_source(page):
    request, _, tmp = page
    work = tmp / "review"
    assert request("POST", "/api/folder", body={"path": str(work)})[0] == 200
    path = work / "originals" / "synthetic.pdf"
    make_pdf(path)
    assert finished(request, request("POST", "/api/detect", body={}))["review"][path.name]["sha256"]
    route = "/api/review/preview?file=synthetic.pdf&page=0"
    assert request("GET", route, with_token=False)[0] == 403
    status, png = request("GET", route)
    assert status == 200 and png[:8] == b"\x89PNG\r\n\x1a\n"
    assert request("GET", route.replace("page=0", "page=-1"))[0] == 400
    path.write_bytes(path.read_bytes() + b"\n")
    assert request("GET", route)[0] == 400
    view = finished(request, request("POST", "/api/redact", body={}))
    assert view["report"][0]["status"] == "not written"


def test_the_page_reaches_nothing_outside_this_computer():
    for name in ("index.html", "app.js", "app.css"):
        text = (PAGE / name).read_text(encoding="utf-8")
        assert "http://" not in text and "https://" not in text, name


def finished(request, start):
    """A job's view once it has ended (the page asks the same way, every 0.7 s)."""
    view = json.loads(start[1])
    assert start[0] == 200 and view["job"]["status"] == "running", start
    for _ in range(600):
        view = json.loads(request("GET", "/api/state")[1])
        if view["job"]["status"] != "running":
            return view
        time.sleep(0.1)
    raise AssertionError("the job never ended")


def test_folder_rules_suggestions_copies_and_markdown(page):
    request, _, tmp = page
    state = json.loads(request("GET", "/api/state")[1])
    assert state == {"folder": None, "suggested": str(tmp / "suggested")}
    assert request("POST", "/api/rules", body={"literals": ["x"]})[0] == 409   # no folder yet

    work = tmp / "work"
    status, body = request("POST", "/api/folder", body={"path": str(work)})
    assert status == 200, body
    assert (work / "originals").is_dir() and (work / "redacted").is_dir()
    make_pdf(work / "originals" / "w2.pdf")

    status, body = request("POST", "/api/redact", body={})
    assert status == 400                                    # nothing to hide yet

    request("POST", "/api/rules", body={"labels": ["Name", "Social security number"]})
    view = finished(request, request("POST", "/api/suggest", body={}))
    assert (view["job"]["what"], view["job"]["status"], view["not_read"]) == ("find", "done", [])
    found = {s["value"]: s for s in view["suggestions"]}
    assert "Casey Example" in found and found["Casey Example"]["covered"]

    literals = list(found) + [v["value"] for s in found.values() for v in s["variants"]]
    view = json.loads(request("POST", "/api/rules", body={"literals": literals, "patterns": []})[1])
    assert view["rules"]["configured"] is True
    assert all(s["covered"] for s in view["suggestions"])
    assert json.loads((work / "pii-rules.json").read_text())["literals"] == literals

    status, body = request("POST", "/api/rules", body={"literals": [], "patterns": ["a*"]})
    assert status == 400                                    # a pattern that matches nothing at all

    view = finished(request, request("POST", "/api/redact", body={}))
    [done] = view["report"]
    assert done["status"] == "written" and (work / "redacted" / done["output"]).is_file()
    assert view["copies"] == 1

    for wrong in ({}, {"sources": []}, {"sources": ["elsewhere"]}, {"sources": "redacted"}):
        assert request("POST", "/api/markdown", body=wrong)[0] == 400
    view = finished(request, request("POST", "/api/markdown", body={"sources": ["redacted"]}))
    [run] = view["markdown"]["runs"]
    assert run["files"] == [{"file": done["output"], "md": "w2.md"}]
    text = (work / "redacted-md" / "w2.md").read_text(encoding="utf-8")
    assert "51,200.00" in text and "Casey" not in text
    assert sorted(p.suffix for p in (work / "redacted").iterdir()) == [".pdf"]   # PDFs only

    # both in one run: the copies' into redacted-md, the originals' into originals-md
    view = finished(request, request("POST", "/api/markdown", body={"sources": ["redacted", "originals"]}))
    assert [r["out"] for r in view["markdown"]["runs"]] == ["redacted-md", "originals-md"]
    assert "Casey" in (work / "originals-md" / "w2.md").read_text(encoding="utf-8")
    assert "Casey" not in (work / "redacted-md" / "w2.md").read_text(encoding="utf-8")


def test_labels_are_saved_and_hide_what_find_found_for_them(page):
    request, _, tmp = page
    work = tmp / "work"
    request("POST", "/api/folder", body={"path": str(work)})
    make_pdf(work / "originals" / "w2.pdf")
    request("POST", "/api/rules", body={"labels": ["Name", "Social security number"]})
    view = finished(request, request("POST", "/api/suggest", body={}))
    assert {lab["name"] for lab in view["library"]["labels"]} >= {"Name", "Address"}
    assert {p["id"] for p in view["library"]["patterns"]} >= {"ssn", "ein", "telephone", "email"}
    found = {s["value"]: s for s in view["suggestions"]}
    assert found["Casey Example"]["rule"] == "label:name" and found["900-11-2222"]["rule"].startswith("label:")

    view = json.loads(request("POST", "/api/rules", body={"labels": ["name", "Member  ID"]})[1])
    assert view["rules"]["labels"] == ["name", "Member ID"] and view["rules"]["configured"] is True
    found = {s["value"]: s for s in view["suggestions"]}
    assert found["Casey Example"]["covered"] and not found["900-11-2222"]["covered"]
    saved = json.loads((work / "pii-rules.json").read_text())
    assert saved["labels"] == ["name", "Member ID"]

    # a rules change from the page keeps the labels the person did not touch
    view = json.loads(request("POST", "/api/rules", body={"literals": ["x y"], "labels": saved["labels"]})[1])
    assert view["rules"]["labels"] == ["name", "Member ID"]

    view = finished(request, request("POST", "/api/redact", body={}))
    [done] = view["report"]
    assert done["status"] == "written", done
    from test_redact import text_of
    text = text_of(work / "redacted" / done["output"])
    assert "Casey" not in text and "51,200.00" in text           # hidden by the Name label alone


def test_nothing_else_starts_while_a_job_runs_and_stop_ends_it(page, monkeypatch):
    from ytax_paperwork.page import server as page_server
    request, _, tmp = page
    work = tmp / "work"
    request("POST", "/api/folder", body={"path": str(work)})
    for n in range(3):
        make_pdf(work / "originals" / f"w2-{n}.pdf")
    gate = threading.Event()

    def slow(paths, on_file=None, skipped=None, **_):
        for n, path in enumerate(paths):
            on_file(n, len(paths), path)
            gate.wait(10)
        return []
    monkeypatch.setattr("ytax_paperwork.suggest.suggest", slow)
    request("POST", "/api/rules", body={"labels": ["Name"]})
    view = json.loads(request("POST", "/api/suggest", body={})[1])
    assert view["job"]["status"] == "running"
    assert request("POST", "/api/redact", body={})[0] == 409
    assert request("POST", "/api/folder", body={"path": str(tmp / "other")})[0] == 409
    request("POST", "/api/job/stop", body={})
    gate.set()
    for _ in range(100):
        view = json.loads(request("GET", "/api/state")[1])
        if view["job"]["status"] != "running":
            break
        time.sleep(0.1)
    assert view["job"]["status"] == "stopped" and isinstance(page_server.Stopped(), Exception)


def test_a_page_with_no_window_ends_on_close_or_once_no_page_asks(tmp_path):
    from ytax_paperwork.page.server import close_when_left
    for how in ("close", "idle"):
        server, url, token = make_server(tmp_path)
        close_when_left(server, idle=0.5 if how == "idle" else 60, every=0.1)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        if how == "close":
            host = url.split("/")[2]
            conn = http.client.HTTPConnection(host, timeout=10)
            conn.request("POST", "/api/quit", body="{}", headers={"Host": host, "X-Token": token,
                                                                 "Content-Type": "application/json"})
            assert json.loads(conn.getresponse().read()) == {"closed": True}
        thread.join(10)
        assert not thread.is_alive(), how
        server.server_close()


def test_gui_runs_the_page_closing_when_left(monkeypatch):
    from ytax_paperwork import cli
    seen = []
    monkeypatch.setattr(cli, "page", lambda argv: seen.append(argv) or 0)
    monkeypatch.setattr(cli, "_leave", lambda code: None)
    monkeypatch.setattr(cli.sys, "argv", ["ytax-paperwork-gui"])
    monkeypatch.setattr(cli.sys, "stdout", None)
    assert cli.gui() == 0 and seen == [["--close-when-left"]]


def test_the_gui_process_is_gone_once_closed(tmp_path):
    """The program itself, in a process of its own: Close on the page ends it (seen 2026-10-27 and
    -28: ytax-paperwork-gui left running after Close on Windows)."""
    import subprocess
    import sys
    proc = subprocess.Popen([sys.executable, "-c", "import sys; from ytax_paperwork.cli import gui; sys.exit(gui())",
                             "--no-browser"], stdout=subprocess.PIPE, text=True, cwd=tmp_path)
    try:
        url = proc.stdout.readline().split(": ", 1)[1].strip()
        host, token = url.split("/")[2], url.split("?t=")[1]
        conn = http.client.HTTPConnection(host, timeout=10)
        conn.request("POST", "/api/quit", body="{}", headers={"Host": host, "X-Token": token,
                                                             "Content-Type": "application/json"})
        assert json.loads(conn.getresponse().read()) == {"closed": True}
        assert proc.wait(15) == 0
    finally:
        if proc.poll() is None:
            proc.kill()


def test_the_found_list_has_one_box_to_tick_or_untick_them_all():
    page = (PAGE / "index.html").read_text(encoding="utf-8")
    assert 'id="tick-all"' in page and "A string is hidden wherever it is printed" in page
    script = (PAGE / "app.js").read_text(encoding="utf-8")
    assert 'el("tick-all").addEventListener("change"' in script and "indeterminate" in script


def test_the_steps_are_kept_without_a_value_or_a_file_name(page):
    request, _, tmp = page
    work = tmp / "work"
    request("POST", "/api/steps", body={"events": [{"do": "page opened"}]})        # held: no folder yet
    request("POST", "/api/folder", body={"path": str(work)})
    make_pdf(work / "originals" / "Casey Example W-2.pdf")
    request("POST", "/api/steps", body={"events": [
        {"do": "click", "at": "#suggest"}, {"do": "type", "at": "#new-literal", "chars": 13},
        {"do": "type", "at": "#new-literal", "value": "Casey Example"},             # a value: dropped
        {"do": "tick", "at": "#suggestion-rows input[type=checkbox].pick-one", "n": 2},
        {"do": "click", "at": "Casey Example"}, {"do": "anything"}]})
    request("POST", "/api/rules", body={"labels": ["Name", "Social security number"]})
    finished(request, request("POST", "/api/suggest", body={}))
    request("POST", "/api/rules", body={"literals": ["Casey Example"], "labels": ["Name", "Member ID"],
                                        "keep": ["900-11-2222"]})
    finished(request, request("POST", "/api/redact", body={}))
    status, body = request("POST", "/api/steps/report", body={})
    assert status == 200
    kept = (work / "ytax-paperwork-steps.jsonl").read_text(encoding="utf-8")
    assert "Casey" not in kept and "900-11-2222" not in kept and "Member" not in kept
    lines = [json.loads(x) for x in kept.splitlines()]
    assert [x["do"] for x in lines][:4] == ["page opened", "folder chosen", "click", "type"]
    ended = [x for x in lines if x["do"] == "job ended"]
    assert ended[0]["what"] == "find" and ended[0]["found"]
    assert ended[-1]["what"] == "make" and ended[-1]["files"] == {"written": 1} and ended[-1]["suffixes"] == {".pdf": 1}
    saved = [x for x in lines if x["do"] == "rules saved"][-1]
    assert (saved["strings"], saved["labels"], saved["own_labels"]) == (1, ["Name"], 1)
    assert saved["kept"] == 1                                    # a string left printed: counted, never named
    report = json.loads(body)["path"]
    assert "Casey" not in open(report, encoding="utf-8").read()


def test_what_the_page_cannot_do_is_said_and_changes_nothing(page, monkeypatch):
    from ytax_paperwork.page import folder_picker
    request, _, tmp = page
    assert request("GET", "/nothing-here")[0] == 404
    assert request("POST", "/api/folder", body={}, headers={"Content-Type": "text/plain"})[0] == 403
    for raw in (b"{not json", b"[1]", b'"text"'):
        assert request("POST", "/api/folder", body=raw)[0] == 400, raw
    assert request("POST", "/api/steps/report", body={})[0] == 409            # no folder yet
    assert request("POST", "/api/folder", body={"path": ""})[0] == 400
    (tmp / "a file").write_text("not a folder")
    status, body = request("POST", "/api/folder", body={"path": str(tmp / "a file")})
    assert status == 400 and b"cannot be used" in body

    def unavailable(start):
        raise folder_picker.PickerUnavailable("no Windows folder picker can be opened from here")
    monkeypatch.setattr(folder_picker, "pick_folder", unavailable)
    status, body = request("POST", "/api/folder/pick", body={})
    assert status == 409 and b"no Windows folder picker" in body
    work = tmp / "work"
    request("POST", "/api/folder", body={"path": str(work)})
    asked = []
    monkeypatch.setattr(folder_picker, "pick_folder", lambda start: asked.append(start))
    assert json.loads(request("POST", "/api/folder/pick", body={})[1]) == {"path": None, "cancelled": True}
    assert len(asked) == 1
    assert request("POST", "/api/elsewhere", body={})[0] == 404

    # a rules file the person broke by hand: read as no rules, and redaction says why it cannot
    (work / "pii-rules.json").write_text("{not json", encoding="utf-8")
    assert json.loads(request("GET", "/api/state")[1])["rules"]["literals"] == []
    (work / "pii-rules.json").write_text('{"configured": false, "literals": ["Casey Example"]}', encoding="utf-8")
    status, body = request("POST", "/api/redact", body={})
    assert status == 400 and b"pii-rules.json cannot be used" in body


def test_a_job_that_fails_says_so_without_its_text(page, monkeypatch):
    request, _, tmp = page
    work = tmp / "work"
    request("POST", "/api/folder", body={"path": str(work)})
    make_pdf(work / "originals" / "w2.pdf")

    def broken(paths, **_):
        raise KeyError("Casey Example")
    monkeypatch.setattr("ytax_paperwork.suggest.suggest", broken)
    request("POST", "/api/rules", body={"labels": ["Name", "Social security number"]})
    view = finished(request, request("POST", "/api/suggest", body={}))
    assert view["job"]["status"] == "failed" and "Casey" not in json.dumps(view)
    lines = (work / "ytax-paperwork-steps.jsonl").read_text(encoding="utf-8")
    assert '"status": "failed"' in lines and "Casey" not in lines


def test_close_while_a_job_runs_stops_it(page, monkeypatch):
    request, _, tmp = page
    work = tmp / "work"
    request("POST", "/api/folder", body={"path": str(work)})
    make_pdf(work / "originals" / "w2.pdf")
    gate = threading.Event()

    def slow(paths, on_file=None, **_):
        on_file(0, 1, paths[0])
        gate.wait(10)
        on_file(1, 1, paths[0])
        return []
    monkeypatch.setattr("ytax_paperwork.suggest.suggest", slow)
    request("POST", "/api/rules", body={"labels": ["Name", "Social security number"]})
    request("POST", "/api/suggest", body={})
    assert json.loads(request("POST", "/api/quit", body={})[1]) == {"closed": True}
    gate.set()
    for _ in range(100):
        view = json.loads(request("GET", "/api/state")[1])
        if view["job"]["status"] != "running":
            break
        time.sleep(0.1)
    assert view["job"]["status"] == "stopped"


def test_rules_emptied_and_a_stop_with_nothing_running(page):
    request, _, tmp = page
    work = tmp / "work"
    request("POST", "/api/folder", body={"path": str(work)})
    view = json.loads(request("POST", "/api/rules", body={"literals": [" "], "labels": []})[1])
    assert view["rules"]["configured"] is False
    assert json.loads((work / "pii-rules.json").read_text())["literals"] == []
    assert request("POST", "/api/job/stop", body={})[0] == 200


# a rules file with a quote missing, as a hand edit leaves it (made-up values)
BROKEN_RULES = '{\n  "configured": true,\n  "literals": [\n    "Jordan Sample",\n    Casey Example"\n  ]\n}\n'


def test_a_rules_file_that_cannot_be_read_is_said_and_never_saved_over(page):
    request, _, tmp = page
    work = tmp / "work"
    work.mkdir()
    (work / "pii-rules.json").write_text(BROKEN_RULES, encoding="utf-8")
    view = json.loads(request("POST", "/api/folder", body={"path": str(work)})[1])
    said = view["rules"]["unreadable"]
    assert "pii-rules.json is in the working folder, and it is not valid JSON at line 5, column 5" in said
    assert "saves nothing over it" in said and "Jordan" not in said and "Casey" not in said
    assert view["rules"]["literals"] == [] and view["rules"]["configured"] is False
    # a tick or a typed string would write over it: refused, the file as it was
    status, body = request("POST", "/api/rules", body={"literals": ["Made Up"], "labels": []})
    assert status == 409 and json.loads(body)["error"] == said
    assert (work / "pii-rules.json").read_text(encoding="utf-8") == BROKEN_RULES
    # the copies: the file is named, not "add at least one thing to hide"
    status, body = request("POST", "/api/redact", body={})
    assert status == 409 and json.loads(body)["error"] == said
    # the steps record says where, never what
    steps = (work / "ytax-paperwork-steps.jsonl").read_text(encoding="utf-8")
    chosen = [json.loads(x) for x in steps.splitlines() if '"folder chosen"' in x]
    assert chosen[-1]["rules"] == {"unreadable": "line 5, column 5"}
    assert "Jordan" not in steps and "Casey" not in steps
    # corrected in an editor and the folder chosen again: read as written
    (work / "pii-rules.json").write_text(BROKEN_RULES.replace("    Casey", '    "Casey'), encoding="utf-8")
    view = json.loads(request("POST", "/api/folder", body={"path": str(work)})[1])
    assert "unreadable" not in view["rules"]
    assert view["rules"]["literals"] == ["Jordan Sample", "Casey Example"]


@pytest.mark.parametrize("write, said, at", [
    (lambda p: p.write_bytes(b'{"literals": ["Jord\xe1n"]}'), "it is not UTF-8 text", "encoding"),
    (lambda p: p.write_text('["Jordan Sample"]', encoding="utf-8"),
     "it is not a set of rules (the file does not begin with {)", "shape"),
    (lambda p: p.mkdir(), "it cannot be opened (", "open"),
])
def test_each_way_a_rules_file_cannot_be_read(page, write, said, at):
    request, _, tmp = page
    work = tmp / "work"
    work.mkdir()
    write(work / "pii-rules.json")
    view = json.loads(request("POST", "/api/folder", body={"path": str(work)})[1])
    assert said in view["rules"]["unreadable"]
    assert view["rules"]["unreadable_at"] == at
    assert request("POST", "/api/rules", body={"literals": ["Made Up"]})[0] == 409


def test_no_rules_file_is_no_rules_not_a_file_that_cannot_be_read(page):
    request, _, tmp = page
    view = json.loads(request("POST", "/api/folder", body={"path": str(tmp / "work")})[1])
    assert "unreadable" not in view["rules"]
    status, body = request("POST", "/api/redact", body={})
    assert status == 400 and json.loads(body)["error"] == "Add at least one thing to hide first."


def test_a_job_says_the_stage_and_page_of_its_file_and_a_new_file_starts_clean():
    from ytax_paperwork.page.server import Job
    job = Job("make")
    job.progress(0, 1, "return.pdf")
    job.part("checking the copy", 11, 40)
    assert {k: job.view()[k] for k in ("done", "of", "file", "stage", "page", "pages")} == {
        "done": 0, "of": 1, "file": "return.pdf", "stage": "checking the copy", "page": 11, "pages": 40}
    job.progress(1, 2, "next.pdf")
    assert (job.view()["stage"], job.view()["page"], job.view()["pages"]) == ("", 0, 0)


def test_blackout_unreadable_pictures_is_kept_through_every_save_and_set_from_the_page(page):
    request, _, tmp = page
    work = tmp / "work"
    work.mkdir()
    (work / "pii-rules.json").write_text(json.dumps({"configured": True, "literals": ["Casey Example"],
                                                     "blackout_unreadable_pictures": True}), encoding="utf-8")
    view = json.loads(request("POST", "/api/folder", body={"path": str(work)})[1])
    assert view["rules"]["blackout_unreadable_pictures"] is True
    request("POST", "/api/rules", body={"literals": ["Casey Example", "Made Up"]})   # no word of it
    assert json.loads((work / "pii-rules.json").read_text())["blackout_unreadable_pictures"] is True
    request("POST", "/api/rules", body={"literals": ["Casey Example"], "blackout_unreadable_pictures": False})
    assert "blackout_unreadable_pictures" not in json.loads((work / "pii-rules.json").read_text())
    view = json.loads(request("POST", "/api/rules", body={"literals": ["Casey Example"],
                                                          "blackout_unreadable_pictures": True})[1])
    assert view["rules"]["blackout_unreadable_pictures"] is True
    steps = [json.loads(x) for x in (work / "ytax-paperwork-steps.jsonl").read_text().splitlines()]
    assert steps[-1]["blackout_unreadable_pictures"] is True and steps[-1]["do"] == "rules saved"


def test_the_ticked_originals_are_written_again_and_nothing_else_is_taken(page):
    request, _, tmp = page
    work = tmp / "work"
    request("POST", "/api/folder", body={"path": str(work)})
    for name in ("a.pdf", "b.pdf"):
        make_pdf(work / "originals" / name)
    request("POST", "/api/rules", body={"literals": ["Casey Example"]})
    finished(request, request("POST", "/api/redact", body={}))
    kept = (work / "redacted" / "a.pdf").read_bytes()
    for bad in ([], ["no such.pdf"], "a.pdf", [3]):
        status, body = request("POST", "/api/redact", body={"only": bad})
        assert status == 400 and json.loads(body)["error"] == "Tick the originals to write again: each one in originals."
    view = finished(request, request("POST", "/api/redact", body={"only": ["b.pdf"]}))
    assert [f["original"] for f in view["report"]] == ["a.pdf", "b.pdf"]
    assert (work / "redacted" / "a.pdf").read_bytes() == kept


def test_stop_is_taken_inside_a_long_file_and_says_where(page, monkeypatch):
    from ytax_paperwork import redact
    import pymupdf
    request, _, tmp = page
    work = tmp / "work"
    request("POST", "/api/folder", body={"path": str(work)})
    doc = pymupdf.open()
    for _ in range(40):
        doc.new_page(width=612, height=792).insert_text((40, 60), "Casey Example", fontsize=9)
    doc.save(work / "originals" / "long.pdf")
    request("POST", "/api/rules", body={"literals": ["Casey Example"]})
    real = redact.find_terms

    def slow(page, rules, *over):               # a long return, a page at a time
        time.sleep(0.05)
        return real(page, rules, *over)
    monkeypatch.setattr(redact, "find_terms", slow)
    start = request("POST", "/api/redact", body={})
    time.sleep(0.4)
    said = json.loads(request("POST", "/api/job/stop", body={})[1])["job"]
    assert said["stopping"] is True
    view = finished(request, start)
    job = view["job"]
    assert (job["status"], job["file"], job["stage"]) == ("stopped", "long.pdf", "finding what to hide")
    assert 0 < job["page"] < 39 and job["pages"] == 40
    assert not any((work / "redacted").iterdir())
    assert [(f["original"], f["status"]) for f in view["report"]] == [("long.pdf", "not written")]


def test_a_job_that_is_stopping_takes_it_at_its_next_page():
    from ytax_paperwork.page.server import Job, Stopped
    job = Job("make")
    job.part("hiding", 3, 9)
    job.stopping.set()
    assert job.view()["stopping"] is True
    with pytest.raises(Stopped):
        job.part("hiding", 4, 9)
    assert (job.stage, job.page) == ("hiding", 3)            # where it was when it stopped


def test_close_waits_for_a_running_job_to_end(monkeypatch):
    from ytax_paperwork.page import server

    class Job:
        status = "running"
    state = server.State(None)
    state.job = Job()
    waited = []

    def sleep(seconds):                          # the job ends while Close waits
        waited.append(seconds)
        state.job.status = "done"
    monkeypatch.setattr(server.time, "sleep", sleep)
    assert state.settle(5) is True and waited == [0.1]
    state.job.status = "running"
    assert state.settle(0) is False


def test_review_checkbox_batch_defaults_and_refusal_count(page):
    from test_detection import pdf
    from test_redact import text_of

    request, _, tmp = page
    work = tmp / "checkboxes"
    assert request("POST", "/api/folder", body={"path": str(work)})[0] == 200
    assert request("POST", "/api/rules", body={
        "labels": ["Name", "Identity Protection PIN", "Routing number"],
    })[0] == 200
    original = work / "originals" / "synthetic.pdf"
    pdf(original, [(40, 60, "Taxpayer name: Casey Example"), (40, 90, "Spouse name: Jordan Sample"),
                   (40, 190, "Identity Protection PIN"), (40, 260, "Routing number")])
    view = finished(request, request("POST", "/api/detect", body={}))
    items = view["review"][original.name]["items"]
    assert sorted(i["action"] or "open" for i in items) == ["hide", "hide", "open", "open"]
    [held] = finished(request, request("POST", "/api/redact", body={}))["report"]
    assert held["status"] == "not written" and held["review_pending"] == 2
    assert "2 review items still need a choice" in held["reason"]

    ids = [i["id"] for i in items]
    def actions(ids, action):
        status, data = request("POST", "/api/review/decision", body={"ids": ids, "action": action})
        assert status == 200, data
        return [item["action"] for item in json.loads(data)["review"][original.name]["items"]]

    assert actions(ids, "keep") == ["keep"] * 4
    assert sorted(action or "open" for action in actions(ids, "hide")) == ["hide", "hide", "open", "open"]
    assert actions([i["id"] for i in items if not i["boxes"]], "keep").count("keep") == 2
    [written] = finished(request, request("POST", "/api/redact", body={}))["report"]
    assert written["status"] == "written"
    text = text_of(work / "redacted" / written["output"])
    assert "Casey Example" not in text and "Jordan Sample" not in text
