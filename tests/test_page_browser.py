# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""The page itself, in a headless browser: every button a person presses, in the order they press
them, against this program's own server. Skipped where Playwright or its browser is not installed.
Synthetic documents only (`test_redact.LINES`)."""
from __future__ import annotations

import json
import threading

import pytest

from ytax_paperwork.page import folder_picker
from ytax_paperwork.page.server import make_server

from test_redact import make_pdf, text_of

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(headless=True)
        except Exception as why:                       # no browser downloaded for this Playwright
            pytest.skip(f"no headless browser here ({type(why).__name__})")
        yield b
        b.close()


@pytest.fixture
def page(browser, tmp_path):
    server, url, _ = make_server(tmp_path / "suggested")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    pg = browser.new_page(viewport={"width": 1100, "height": 1000})
    pg.set_default_timeout(30_000)
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("dialog", lambda d: (errors.append(f"asked: {d.message}"), d.dismiss()))   # none is expected
    pg.goto(url)
    yield pg, tmp_path
    assert errors == [], errors
    server.shutdown()
    server.server_close()


def job_done(pg, note):
    """A job's note is emptied when it starts and written when it ends."""
    pg.wait_for_selector(f"{note}:not(:empty)")


def test_only_selected_name_variations_become_document_wide_strings(page):
    pg, tmp = page
    work = tmp / "name choices"
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    pg.wait_for_selector("#originals-step:not([hidden])")
    pg.click('.tab[data-go="3"]')
    pg.locator(".name-picker summary").click()
    pg.fill("#name-given", "Casey Avery")
    pg.fill("#name-family", "de la Cruz")
    pg.click("#name-suggest")
    original = pg.get_by_role("checkbox", name="Casey Avery de la Cruz", exact=True)
    assert original.is_checked()
    original.uncheck()
    pg.get_by_role("checkbox", name="de la Cruz, Casey A.", exact=True).check()
    pg.get_by_role("checkbox", name="C. de la Cruz", exact=True).check()
    pg.click("#name-add")
    pg.wait_for_selector("#name-note:has-text('Selected names added')")
    rules = json.loads((work / "pii-rules.json").read_text(encoding="utf-8"))
    assert set(rules["literals"]) == {"de la Cruz, Casey A.", "C. de la Cruz"}
    assert pg.get_by_role("checkbox", name="C. de la Cruz", exact=True).is_disabled()
    pg.fill("#name-family", "Example")
    assert pg.locator("#name-choices").is_hidden()


def test_review_specific_places_and_draw_a_manual_redaction(page):
    pg, tmp = page
    from test_detection import pdf
    work = tmp / "review"
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    pg.wait_for_selector("#originals-step:not([hidden])")
    pdf(work / "originals" / "synthetic.pdf", [
        (40, 62, "Taxpayer name"), (170, 62, "Casey Example"),
        (40, 155, "A private note"),
        (40, 235, "Wages"), (280, 235, "51,200.00"),
    ])
    (work / "pii-rules.json").write_text(json.dumps({"configured": True, "labels": ["Name"]}))
    pg.click('.tab[data-go="3"]')
    pg.click('.subtab[data-sub="b"]')
    pg.click("#detect")
    pg.wait_for_selector("#review-rows tr:has-text('Casey Example')")
    assert pg.locator("#review-rows input[type=checkbox]").first.is_checked()
    pg.click("#review-open")
    pg.wait_for_selector("#review-canvas")
    bounds = pg.locator("#review-canvas").bounding_box()
    pg.mouse.move(bounds["x"] + bounds["width"] * 0.055, bounds["y"] + bounds["height"] * 0.18)
    pg.mouse.down()
    pg.mouse.move(bounds["x"] + bounds["width"] * 0.21, bounds["y"] + bounds["height"] * 0.205)
    pg.mouse.up()
    pg.click("#review-draw-save")
    pg.wait_for_selector("#review-rows tr:has-text('Manual redaction')", state="attached")
    pg.click("#review-close")
    pg.click('.tab[data-go="4"]')
    pg.click("#redact")
    pg.wait_for_selector("#report-rows td.written")
    [copy] = (work / "redacted").glob("*.pdf")
    text = text_of(copy)
    assert "Casey Example" not in text and "A private note" not in text and "51,200.00" in text


def test_review_combines_rules_and_holds_a_copy_until_confirmed(page):
    pg, tmp = page
    from test_detection import pdf
    work = tmp / "review with rules"
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    pg.wait_for_selector("#originals-step:not([hidden])")
    pdf(work / "originals" / "private.pdf", [
        (40, 62, "Taxpayer name"), (170, 62, "Casey Example"),
        (40, 155, "Memo for Morgan Sample"),
    ])
    pdf(work / "originals" / "totals.pdf", [(40, 235, "Wages"), (280, 235, "51,200.00")])
    (work / "pii-rules.json").write_text(json.dumps({
        "configured": True, "literals": ["Morgan Sample"], "labels": ["Name"],
    }), encoding="utf-8")

    pg.click('.tab[data-go="3"]')
    pg.click('.subtab[data-sub="b"]')
    pg.click("#detect")
    pg.wait_for_selector("#review-rows tr:has-text('Casey Example')")
    assert pg.locator("#review-rows input[type=checkbox]").first.is_checked()
    pg.click('.tab[data-go="4"]')
    pg.click("#redact")
    pg.wait_for_selector("#report-rows tr:has-text('Nothing was hidden')")
    [copy] = (work / "redacted").glob("*.pdf")
    text = text_of(copy)
    assert "Casey Example" not in text and "Morgan Sample" not in text

    pg.click('.tab[data-go="3"]')
    pg.locator("#review-file").select_option("totals.pdf")
    pg.click("#review-open")
    pg.click("#review-confirm-empty")
    pg.wait_for_selector("#review-confirm-empty:has-text('Undo')")
    pg.click("#review-close")
    pg.click('.tab[data-go="4"]')
    pg.click("#redact")
    pg.wait_for_selector("#report-rows tr:has-text('You confirmed that this document needs no redaction')")
    assert len(list((work / "redacted").glob("*.pdf"))) == 2


def test_folder_rules_find_redact_markdown_steps_and_close(page, monkeypatch):
    pg, tmp = page
    work = tmp / "work"

    # 1 the folder: Browse cannot open a window here and says so; a typed folder is used. The
    # picker is refused on every system: on Windows the real one would open on the desktop.
    def no_picker(start=""):
        raise folder_picker.PickerUnavailable("no Windows folder picker can be opened from here")
    monkeypatch.setattr(folder_picker, "pick_folder", no_picker)
    pg.click("#browse")
    pg.wait_for_selector("#folder-error:not([hidden])")
    assert "type the folder instead" in pg.inner_text("#folder-error")
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    pg.wait_for_selector("#originals-step:not([hidden])")        # on to step 2

    # 2 the originals: put in the folder, then "look again"
    assert pg.locator("#originals li:has-text('w2.pdf')").count() == 0
    make_pdf(work / "originals" / "w2.pdf")
    pg.click("#look-again")
    pg.wait_for_selector("#originals li:has-text('w2.pdf')")

    # 3a a label, then a string and a regular expression of one's own, in one box
    pg.click('.tab[data-go="3"]')
    assert pg.locator(".subtabs .subtab").first.inner_text() == "Your rules"
    assert pg.locator("#new-own").is_visible()
    assert pg.locator('.subpanel[data-sub="a"] h3').first.inner_text() == "A string or a regular expression of your own"
    assert pg.locator('.subtab[data-sub="c"]').count() == 0                     # two parts, not three
    pg.click("#rules-help")                                                     # Help: what each rule is
    pg.wait_for_selector("#help-dialog[open]")
    assert pg.inner_text("#help-regex") and pg.inner_text("#help-example")
    pg.click("#help-close")
    pg.wait_for_selector("#help-dialog", state="hidden")
    pg.fill("#new-label", "Employee's name")
    pg.press("#new-label", "Enter")
    pg.wait_for_selector("#labels li:has-text(\"Employee's name\")")
    pg.fill("#new-own", "Casey Example")
    pg.press("#new-own", "Enter")                                               # Enter adds a string
    pg.wait_for_selector("#own-rules li:has-text('String: Casey Example')")
    pg.fill("#new-own", "C. Example")
    pg.click("#add-literal")
    pg.wait_for_selector("#own-rules li:has-text('String: C. Example')")
    pg.fill("#new-own", r"CX-\d{4}")
    pg.click("#add-pattern")
    pg.wait_for_selector("#own-rules li:has-text('Regular expression: CX-')")
    rules = json.loads((work / "pii-rules.json").read_text(encoding="utf-8"))
    assert "Casey Example" in rules["literals"] and r"CX-\d{4}" in rules["patterns"]

    pg.locator("#patterns li:has-text('Social security number') input").first.check()

    # 3b Find more: untick all, tick all, add the ticked ones
    pg.click('.subtab[data-sub="b"]')
    pg.click("#suggest")
    job_done(pg, "#suggest-note")
    pg.wait_for_selector("#suggestions:not([hidden])")
    if pg.is_checked("#tick-all"):
        pg.click("#tick-all")
    # untick all reaches only what is selected: what the rules hide stays ticked (its own box
    # unticks it, test_unticking_what_the_rules_hide); nothing else is ticked
    assert pg.locator("#suggestion-rows input.pick-one:checked:not(.is-covered)").count() == 0
    assert pg.locator("#suggestion-rows input.is-covered:not(:checked)").count() == 0
    pg.click("#tick-all")
    assert pg.locator("#suggestion-rows input.pick-one:not(:checked)").count() == 0
    pg.click("#add-ticked")
    pg.wait_for_selector("#added-note:not(:empty)")

    # 4 the copies, with the rules: no rule's text left in the copy
    pg.click('.tab[data-go="4"]')
    pg.click("#redact")
    job_done(pg, "#redact-note")
    pg.wait_for_selector("#report-rows tr")
    copy = text_of(work / "redacted" / "w2.pdf")
    assert "Casey Example" not in copy and "900-11-2222" not in copy and "51,200.00" in copy

    # 5 Markdown of the copies
    pg.click('.tab[data-go="5"]')
    if not pg.is_checked("#md-redacted"):
        pg.check("#md-redacted")
    pg.click("#markdown")
    job_done(pg, "#markdown-note")
    made = list((work / "redacted-md").rglob("*.md"))
    assert made and "Casey Example" not in made[0].read_text(encoding="utf-8")

    # 5 the prompt for an AI assistant, copied whole (without the page mark this program writes)
    pg.context.grant_permissions(["clipboard-read", "clipboard-write"])
    pg.click("#ai-prompt-copy")
    pg.wait_for_selector("#ai-prompt-note:has-text('Copied.')")
    # the Windows clipboard ends lines with \r\n: the same text, as Windows keeps it
    copied = pg.evaluate("navigator.clipboard.readText()").replace("\r\n", "\n")
    assert copied.startswith("Transcribe the attached document to Markdown") and "<!--" not in copied
    assert copied == pg.input_value("#ai-prompt")
    assert copied.rstrip().endswith("- Put the transcription in a downloadable Markdown file only.")

    # the steps, saved for a report, hold no value; Close ends the page
    pg.click("#steps-save")
    pg.wait_for_selector("#steps-note:has-text('Saved as')")
    kept = (work / "ytax-paperwork-steps.jsonl").read_text(encoding="utf-8")
    assert "Casey" not in kept and "900-11" not in kept
    pg.click("#quit-bottom")
    pg.wait_for_selector("#closed:not([hidden])")


def test_select_all_ticks_every_label_or_pattern_and_unticks_them_keeping_ones_own(page):
    pg, tmp = page
    work = tmp / "work"
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    pg.wait_for_selector("#originals-step:not([hidden])")
    pg.click('.tab[data-go="3"]')
    pg.click('.subtab[data-sub="a"]')
    pg.fill("#new-label", "Member ID")
    pg.press("#new-label", "Enter")
    pg.wait_for_selector("#labels li:has-text('Your label: Member ID')")
    pg.fill("#new-own", r"CX-\d{4}")
    pg.click("#add-pattern")
    pg.wait_for_selector("#own-rules li:has-text('Regular expression: CX-')")

    def rules():
        return json.loads((work / "pii-rules.json").read_text(encoding="utf-8"))

    for which, key, own in (("labels", "labels", "Member ID"), ("patterns", "patterns", r"CX-\d{4}")):
        boxes = f"#{which} input[type=checkbox]"
        listed = pg.locator(boxes).count()
        assert listed > 1
        if pg.is_checked(f"#{which}-all"):                              # whatever it starts as
            pg.click(f"#{which}-all")
            pg.wait_for_selector(f"{boxes}:checked", state="detached")
        pg.locator(boxes).first.check()                                  # one of them: partly ticked
        pg.wait_for_selector(f"#{which}-all:indeterminate")
        pg.click(f"#{which}-all")                                        # all of them
        pg.wait_for_selector(f"{boxes}:not(:checked)", state="detached")
        assert pg.is_checked(f"#{which}-all")
        assert len(rules()[key]) == listed + 1 and own in rules()[key]
        pg.click(f"#{which}-all")                                        # none of them; one's own stays
        pg.wait_for_selector(f"{boxes}:checked", state="detached")
        assert not pg.is_checked(f"#{which}-all")
        assert rules()[key] == [own]


def test_unticking_what_the_rules_hide(page):
    """2026-10-28: a found value the rules hide can be unticked, a name with its variations. One of
    your strings is taken out; one a label finds is kept printed (`keep`), and ticked again it is
    hidden again. The group's "In your rules" unticks to take its rule out."""
    pg, tmp = page
    work = tmp / "work"
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    pg.wait_for_selector("#originals-step:not([hidden])")
    make_pdf(work / "originals" / "w2.pdf")
    pg.click('.tab[data-go="3"]')
    pg.click('.subtab[data-sub="a"]')
    pg.locator("#labels li:has-text('Name') input").first.check()          # the Name label
    pg.wait_for_selector("#labels li:has-text('Name') input:checked")
    for own in ("Casey Example", "Example, Casey", "900-11-2222"):        # the name, and a number, as strings
        pg.fill("#new-own", own)
        pg.press("#new-own", "Enter")
        pg.wait_for_selector(f"#own-rules li:has-text('String: {own}')")

    pg.locator("#patterns li:has-text('Social security number') input").first.check()

    def rules():
        return json.loads((work / "pii-rules.json").read_text(encoding="utf-8"))

    pg.click('.subtab[data-sub="b"]')
    pg.click("#suggest")
    job_done(pg, "#suggest-note")
    name = '#suggestion-rows input[aria-label="Hide Casey Example"]'
    variant = '#suggestion-rows input.pick-one[value="Example, Casey"]'
    pg.wait_for_selector(f"{name}.is-covered:checked")
    assert pg.is_checked(variant) and pg.is_enabled(name)

    pg.uncheck(name)                                                      # the name and its variations
    pg.wait_for_selector(f"{name}.is-kept:not(:checked)")
    assert not pg.is_checked(variant)
    saved = rules()
    assert saved["literals"] == ["900-11-2222"]                           # the name's strings taken out
    assert {x.casefold() for x in saved["keep"]} == {"casey example", "example, casey", "example casey"}
    assert saved["labels"] == ["Name"]                                    # the label stays
    assert "Left printed" in pg.inner_text("#suggestion-rows tr:has(input[aria-label='Hide Casey Example'])")
    pg.click('.subtab[data-sub="a"]')
    pg.wait_for_selector("#own-rules li:has-text('Not hidden: Casey Example')")
    pg.click('.subtab[data-sub="b"]')

    pg.check(variant)                                                     # one variation hidden again
    pg.wait_for_selector(f"{variant}.is-covered:checked")
    assert {x.casefold() for x in rules()["keep"]} == {"casey example", "example casey"}
    assert not pg.is_checked(name)
    pg.check(name)                                                        # and the rest
    pg.wait_for_selector(f"{name}.is-covered:checked")
    assert rules()["keep"] == []

    pg.uncheck('#suggestion-rows tr.group[data-group="pattern:ssn"] .rule-on input')
    pg.wait_for_selector('#suggestion-rows tr.group[data-group="pattern:ssn"] button:has-text("Hide everything")')
    # a value only one of your strings hides: unticked, it is taken out, and the row says so
    number = '#suggestion-rows input[aria-label="Hide 900-11-2222"]'
    pg.uncheck(number)
    pg.wait_for_selector(f"{number}:not(.is-covered):not(:checked)")
    assert rules()["literals"] == [] and rules()["keep"] == []
    assert "Taken out of your strings" in pg.inner_text("#suggestion-rows tr:has(input[aria-label='Hide 900-11-2222'])")

    # the Name group's "In your rules" unticks: the label is taken out of the rules
    badge = '#suggestion-rows tr.group[data-group="label:name"] .rule-on input'
    assert pg.is_checked(badge)
    pg.uncheck(badge)
    pg.wait_for_selector('#suggestion-rows tr.group[data-group="label:name"] button:has-text("Hide everything")')
    assert rules()["labels"] == []


def test_a_running_find_holds_the_page_until_waited_on_or_stopped(page, monkeypatch):
    pg, tmp = page
    work = tmp / "work"
    gate = threading.Event()

    def slow(paths, on_file=None, skipped=None, **_):
        for n, path in enumerate(paths):
            on_file(n, len(paths), path)
            gate.wait(20)
        return []
    monkeypatch.setattr("ytax_paperwork.suggest.suggest", slow)
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    pg.wait_for_selector("#originals-step:not([hidden])")
    make_pdf(work / "originals" / "w2.pdf")
    pg.click("#look-again")
    pg.wait_for_selector("#originals li:has-text('w2.pdf')")
    pg.click('.tab[data-go="3"]')
    pg.click('.subtab[data-sub="b"]')
    (work / "pii-rules.json").write_text(json.dumps({"configured": True, "labels": ["Name"]}))
    pg.click("#suggest")
    pg.wait_for_selector("#find-job:not([hidden])")
    pg.click('.tab[data-go="4"]')
    pg.wait_for_selector("#job-guard:not([hidden])")
    pg.click("#job-guard-stay")
    pg.wait_for_selector("#job-guard", state="hidden")
    assert pg.is_visible("#rules-step")
    pg.click('.tab[data-go="4"]')
    pg.click("#job-guard-stop")
    gate.set()
    pg.wait_for_selector("#make-step:not([hidden])")
    pg.wait_for_selector("#job-guard", state="hidden")


def test_where_the_prompt_cannot_be_copied_it_is_selected_to_copy(browser, tmp_path):
    # no clipboard, and a clipboard that refuses: either way the prompt is selected, and said so
    server, url, _ = make_server(tmp_path)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for script in ("Object.defineProperty(navigator, 'clipboard', {value: undefined})",
                       "Object.defineProperty(navigator, 'clipboard', {value: {writeText: () => Promise.reject(1)}})"):
            pg = browser.new_page()
            pg.add_init_script(script)
            pg.goto(url)
            pg.evaluate("document.getElementById('ai-prompt-copy').click()")
            pg.wait_for_selector("#ai-prompt-note:has-text('selected')", state="attached")   # step 5 not shown
            assert pg.evaluate("(t => t.value.slice(t.selectionStart, t.selectionEnd))"
                               "(document.getElementById('ai-prompt'))").startswith("Transcribe the attached")
            pg.close()
    finally:
        server.shutdown()
        server.server_close()


def test_a_rules_file_that_cannot_be_read_is_said_on_the_page(page):
    """2026-11-04: a pii-rules.json with a quote missing was taken as no rules, and Write the copies
    said only "Add at least one thing to hide first." The page now names the file and where it
    cannot be read, on the folder step, the rules step and at Write the copies, and a string added
    is refused rather than saved over it."""
    pg, tmp = page
    work = tmp / "work"
    (work / "originals").mkdir(parents=True)
    make_pdf(work / "originals" / "w2.pdf")
    broken = '{\n  "literals": [\n    Casey Example"\n  ]\n}\n'
    (work / "pii-rules.json").write_text(broken, encoding="utf-8")
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    # the page moves on to the originals step; the folder step holds the note for a return to it
    pg.wait_for_selector("#folder-rules-unreadable:not([hidden])", state="attached")
    said = pg.text_content("#folder-rules-unreadable")
    assert "pii-rules.json is in the working folder, and it is not valid JSON at line 3, column 5" in said
    pg.click('.tab[data-go="3"]')
    assert pg.text_content("#rules-unreadable") == said
    pg.click('.subtab[data-sub="a"]')
    pg.fill("#new-own", "Made Up")
    pg.press("#new-own", "Enter")
    pg.wait_for_selector("#rules-error:not([hidden])")
    assert pg.text_content("#rules-error") == said
    pg.click('.tab[data-go="4"]')
    pg.click("#redact")
    pg.wait_for_selector("#redact-error:not([hidden])")
    assert pg.text_content("#redact-error") == said
    assert (work / "pii-rules.json").read_text(encoding="utf-8") == broken


def test_tick_rows_to_write_again_and_take_pictures_out_whole(page):
    """2026-11-04: Take out pictures OCR reads no words in, and black out where they were, is a
    tick box saved in pii-rules.json; after a run, rows ticked in the table are written again, the others left."""
    pg, tmp = page
    work = tmp / "work"
    (work / "originals").mkdir(parents=True)
    for name in ("a.pdf", "b.pdf"):
        make_pdf(work / "originals" / name)
    (work / "pii-rules.json").write_text(json.dumps({"configured": True, "literals": ["Casey Example"]}),
                                         encoding="utf-8")
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    pg.wait_for_selector("#folder-now:not([hidden])", state="attached")
    pg.click('.tab[data-go="4"]')
    assert pg.is_hidden("#redact-ticked")
    pg.check("#blackout-pictures")
    pg.wait_for_selector("#blackout-pictures:checked")
    for _ in range(50):
        if json.loads((work / "pii-rules.json").read_text()).get("blackout_unreadable_pictures"):
            break
        pg.wait_for_timeout(100)
    assert json.loads((work / "pii-rules.json").read_text())["blackout_unreadable_pictures"] is True
    pg.click("#redact")
    job_done(pg, "#redact-note")
    pg.wait_for_selector("#report-rows tr")
    assert pg.is_disabled("#redact-ticked")
    kept = (work / "redacted" / "a.pdf").read_bytes()
    pg.check("#report-rows tr:nth-child(2) input.again")
    assert pg.text_content("#redact-ticked") == "Redact the 1 ticked file again"
    assert pg.is_visible("#redo-hint")
    pg.click("#redact-ticked")
    job_done(pg, "#redact-note")                    # the note is emptied on the click, then written
    assert "2 of 2 redacted" in pg.text_content("#redact-note")
    assert (work / "redacted" / "a.pdf").read_bytes() == kept
    assert pg.text_content("#redact-ticked") == "Redact the ticked files again"
    steps = (work / "ytax-paperwork-steps.jsonl").read_text()
    assert '"blackout_unreadable_pictures": true' in steps and "Casey" not in steps


def test_stop_inside_a_long_file_says_where_it_stopped(page, monkeypatch):
    """2026-11-04: Stop is taken at the next page of a long file, and the page says where."""
    import time
    import pymupdf
    from ytax_paperwork import redact
    pg, tmp = page
    work = tmp / "work"
    (work / "originals").mkdir(parents=True)
    doc = pymupdf.open()
    for _ in range(60):
        doc.new_page(width=612, height=792).insert_text((40, 60), "Casey Example", fontsize=9)
    doc.save(work / "originals" / "long.pdf")
    (work / "pii-rules.json").write_text(json.dumps({"configured": True, "literals": ["Casey Example"]}),
                                         encoding="utf-8")
    real = redact.find_terms
    monkeypatch.setattr(redact, "find_terms", lambda page, rules, *over: (time.sleep(0.1), real(page, rules, *over))[1])
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    pg.wait_for_selector("#folder-now:not([hidden])", state="attached")
    pg.click('.tab[data-go="4"]')
    pg.click("#redact")
    pg.wait_for_selector("#make-job:not([hidden]) .job-said:has-text('finding what to hide, page')")
    pg.click("#make-job .job-stop")
    job_done(pg, "#redact-note")
    said = pg.text_content("#redact-note")
    assert said.startswith("Stopped at long.pdf, finding what to hide, page ") and " of 60. " in said
    assert said.endswith("Its copy is not written; the copies written before it are kept.")


def test_the_report_lists_only_what_to_look_at_and_its_names_keep_their_width(page):
    """2026-11-05: a row listed every string blacked out beside an amount, and the long account
    squeezed the tick and the file names to two letters a line."""
    pg, tmp = page
    work = tmp / "work"
    (work / "originals").mkdir(parents=True)
    make_pdf(work / "originals" / "a-long-file-name-for-the-table.pdf")
    (work / "pii-rules.json").write_text(json.dumps({"configured": True, "literals": ["Casey Example"]}),
                                         encoding="utf-8")
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    pg.wait_for_selector("#folder-now:not([hidden])", state="attached")
    pg.click('.tab[data-go="4"]')
    pg.click("#redact")
    job_done(pg, "#redact-note")
    pg.wait_for_selector("#report-rows tr")
    cells = pg.query_selector_all("#report-rows tr td")
    said = cells[3].text_content()
    assert said.startswith("1 place blacked out") or said.split(" ")[1] == "places", said
    assert "Casey" not in said and "close to" not in said
    # a 34-letter name on one line is wider than 150 px; two letters a line were about 20
    assert cells[1].bounding_box()["width"] > 150 and cells[2].bounding_box()["width"] > 150


def test_review_checkboxes_bulk_filter_and_return_from_make(page):
    from test_detection import pdf

    pg, tmp = page
    work = tmp / "review checkbox choices"
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    pg.wait_for_selector("#originals-step:not([hidden])")
    pdf(work / "originals" / "first.pdf", [
        (40, 60, "Taxpayer name: Casey Example"),
        (40, 90, "Spouse name: Jordan Sample"),
        (40, 190, "Identity Protection PIN"),
    ])
    pdf(work / "originals" / "second.pdf", [(40, 60, "Taxpayer name: Morgan Fiction")])
    (work / "pii-rules.json").write_text(json.dumps({"configured": True, "labels": ["Name", "Identity Protection PIN"]}))
    pg.click('.tab[data-go="3"]')
    pg.click('.subtab[data-sub="b"]')
    pg.click("#detect")
    pg.wait_for_selector("#review-rows tr:has-text('Mark the area on the page')")
    all_box = pg.locator("#review-all")
    assert all_box.is_checked()
    pg.click('.tab[data-go="4"]')
    assert "1 review item" in pg.locator("#make-review-notice").inner_text()
    pg.click("#redact")
    report = pg.locator("#report-rows tr").filter(has_text="first.pdf")
    report.get_by_role("button", name="Review this file", exact=True).click()
    assert pg.locator("#review-file").input_value() == "first.pdf"
    boxes = pg.locator("#review-rows input[type=checkbox]")
    assert boxes.count() == 3
    all_box.uncheck()
    sync_api.expect(all_box).to_be_enabled()
    sync_api.expect(all_box).not_to_be_checked()
    assert all(not box.is_checked() for box in boxes.all())
    boxes.nth(1).check()
    sync_api.expect(all_box).to_be_enabled()
    sync_api.expect(all_box).to_have_js_property("indeterminate", True)
    all_box.check()
    sync_api.expect(all_box).to_be_enabled()
    sync_api.expect(all_box).to_be_checked()
    assert all(box.is_checked() for box in boxes.all())
    pg.locator("#review-rows tr").filter(has_text="IP PIN").get_by_role("checkbox").uncheck()
    sync_api.expect(all_box).to_be_enabled()
    sync_api.expect(all_box).to_have_js_property("indeterminate", True)
    pg.locator("#review-file").select_option("")
    assert pg.locator("#review-rows tr").filter(has_text="Morgan Fiction").get_by_role("checkbox").is_checked()
    pg.click('.tab[data-go="4"]')
    assert pg.locator("#make-review-notice").is_hidden()
    pg.click("#redact")
    report.locator("td.written").wait_for()


def test_reopened_folder_shows_open_review_items_on_make(page):
    from test_detection import detect, pdf
    from ytax_paperwork import review

    pg, tmp = page
    work = tmp / "saved review"
    (work / "originals").mkdir(parents=True)
    pdf(work / "originals" / "synthetic.pdf", [(40, 60, "Identity Protection PIN")])
    review.save(work, detect(work))
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    pg.wait_for_selector("#rules-step:not([hidden])")
    pg.click('.tab[data-go="4"]')
    assert "1 review item" in pg.locator("#make-review-notice").inner_text()
    pg.click("#make-review-open")
    pg.wait_for_selector("#review-rows tr:has-text('Mark the area on the page')")


def test_same_text_has_one_row_with_independent_place_choices(page):
    from ytax_paperwork import review
    import pymupdf

    pg, tmp = page
    work = tmp / "grouped review"
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    pg.wait_for_selector("#originals-step:not([hidden])")
    (work / "pii-rules.json").write_text(json.dumps({"configured": True, "literals": ["Casey Example"]}))
    with pymupdf.open() as doc:
        for text in ("Casey Example", "CASEY EXAMPLE", "Casey Example"):
            doc.new_page().insert_text((50, 65), text)
        doc.save(work / "originals" / "synthetic.pdf")
    pg.click('.tab[data-go="3"]')
    pg.click('.subtab[data-sub="b"]')
    pg.click("#detect")
    row = pg.locator("#review-rows tr")
    sync_api.expect(row).to_have_count(1)
    sync_api.expect(row).to_contain_text("3 places")
    sync_api.expect(pg.locator("#detect-rules")).to_have_text("Last Find used 1 string.")
    row.locator("summary").click()
    assert row.locator("button:not(.action-info)").filter(has_text="Preview").count() == 3
    row.get_by_role("button", name="Preview page 2", exact=True).click()
    sync_api.expect(pg.locator("#review-page-label")).to_have_text("synthetic.pdf, page 2")
    pg.click("#review-close")

    group = row.locator("td:last-child input")
    group.uncheck()
    sync_api.expect(group).to_be_enabled()
    assert [i["action"] for i in review.load(work)["synthetic.pdf"]["items"]] == ["keep"] * 3
    group.check()
    sync_api.expect(group).to_be_enabled()
    row.get_by_role("checkbox", name="Hide place 2 on page 2").uncheck()
    sync_api.expect(group).to_be_enabled()
    sync_api.expect(group).to_have_js_property("indeterminate", True)
    items = review.load(work)["synthetic.pdf"]["items"]
    assert [i["action"] for i in items] == ["hide", "keep", "hide"]
    assert len({item["group_id"] for item in items}) == 1
    assert all(not {"value", "group_value", "label"} & item.keys() for item in items)

    pg.click('.tab[data-go="1"]')
    pg.click("#use-folder")
    pg.wait_for_selector("#rules-step:not([hidden])")
    pg.click('.subtab[data-sub="b"]')
    sync_api.expect(row).to_have_count(1)
    sync_api.expect(row).to_contain_text("3 places")
    sync_api.expect(row).not_to_contain_text("Casey Example")
    sync_api.expect(group).to_have_js_property("indeterminate", True)


def test_suggestion_preview_moves_between_pages_and_files_without_saving(page):
    import pymupdf

    pg, tmp = page
    work = tmp / "suggestion preview"
    (work / "originals").mkdir(parents=True)
    rules = work / "pii-rules.json"
    rules.write_text(json.dumps({"configured": True, "labels": ["Name"]}))
    for name, count in (("first.pdf", 2), ("second.pdf", 1)):
        with pymupdf.open() as doc:
            for _ in range(count):
                doc.new_page().insert_text((40, 60), "Employee's name: Casey Example")
            doc.save(work / "originals" / name)
    pg.fill("#folder", str(work))
    pg.click("#use-folder")
    pg.wait_for_selector("#rules-step:not([hidden])")
    pg.click('.subtab[data-sub="b"]')
    pg.click("#suggest")
    pg.locator("#suggestion-rows tr").filter(has_text="Casey Example").get_by_role(
        "button", name="Preview", exact=True,
    ).click()
    pg.wait_for_selector("#review-canvas:visible")
    assert pg.locator("#review-canvas").evaluate("""canvas => {
        const data = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height / 4).data;
        return data.some((value, i) => i % 4 === 0 && value === 0 && data[i + 1] === 107 && data[i + 2] === 230);
    }""")
    assert pg.locator("#review-actions").is_hidden()
    assert pg.locator("#review-prev").is_disabled()
    for expected in ("first.pdf, page 2", "second.pdf, page 1"):
        pg.click("#review-next")
        sync_api.expect(pg.locator("#review-page-label")).to_have_text(expected)
        pg.wait_for_selector("#review-canvas:visible")
    assert pg.locator("#review-next").is_disabled()
    pg.click("#review-prev")
    sync_api.expect(pg.locator("#review-page-label")).to_have_text("first.pdf, page 2")
    pg.click("#review-close")
    assert not (work / "PRIVATE-redaction-review.json").exists()
    assert json.loads(rules.read_text()) == {"configured": True, "labels": ["Name"]}


def test_visible_actions_have_keyboard_accessible_info(page):
    pg, tmp = page
    pg.fill("#folder", str(tmp / "info"))
    pg.click("#use-folder")
    pg.wait_for_selector("#originals-step:not([hidden])")
    for step in range(1, 6):
        pg.click(f'.tab[data-go="{step}"]')
        actions = pg.locator("button:visible:not(.action-info)")
        assert actions.count() > 0
        for action in actions.all():
            sync_api.expect(action.locator("xpath=following-sibling::button[1]")).to_have_class("action-info")

    pg.click('.tab[data-go="3"]')
    pg.click('.subtab[data-sub="b"]')
    about = pg.get_by_role("button", name="About Find private information", exact=True).last
    note = pg.locator("#action-help-note")
    about.click()
    sync_api.expect(note).to_contain_text("saves the review choices")
    sync_api.expect(about).to_have_attribute("aria-expanded", "true")
    sync_api.expect(about).to_have_attribute("aria-controls", "action-help-note")
    pg.locator("#rules-step h2").click()
    sync_api.expect(note).to_be_hidden()
    about.focus()
    pg.keyboard.press("Enter")
    sync_api.expect(note).to_be_visible()
    pg.keyboard.press("Escape")
    sync_api.expect(about).to_have_attribute("aria-expanded", "false")
    sync_api.expect(note).to_be_hidden()
    pg.keyboard.press("Space")
    sync_api.expect(note).to_be_visible()
    pg.keyboard.press("Space")
    sync_api.expect(note).to_be_hidden()
