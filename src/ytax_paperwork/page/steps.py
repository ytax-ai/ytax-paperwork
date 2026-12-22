# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""The steps taken on the page, kept so a problem can be followed back and the same steps done
again over synthetic documents.

The page sends each step as it happens: which button, tab or tick (by the page's own names for
them, `#redact`, `[data-go='3']`, a row's place in its list), and how many characters were typed.
Each is checked here against that shape and anything else is dropped. When a long step ends, what
it did is added, counted: the suggestions found by each rule, and the files redacted, copied over
or not copied with the reasons ytax-paperwork gave (its own sentences, digits taken out). The rules
are counted, with the names of ytax-paperwork's own labels and patterns in use. So the file never holds
a name, a number, a file or folder name, or anything typed.

They go into `ytax-paperwork-steps.jsonl` in the working folder, one line each, with the seconds since
the page opened. `report` writes them, with the version, into one file in the working folder for
a person to send.
"""
from __future__ import annotations

import collections
import datetime
import json
import platform
import re
import threading
import time
from pathlib import Path

STEPS = "ytax-paperwork-steps.jsonl"
_LEGACY_STEPS = "ytax-intake-steps.jsonl"
DOINGS = ("click", "tick", "untick", "type", "page error", "page opened")
# the page's own names for what was used: `#id`, a tag of the page's with an attribute or a class,
# or one inside an `#id` (`#suggestion-rows input[type=checkbox].pick-one`); never free text
_TAG = r"(?:button|input|summary|label|span|li|td|th|tr|a)"
_ATTR = r"\[(?:type=checkbox|type=text|data-go='\d'|data-sub='[a-c]'|data-sub-go='[a-c]')\]"
# the page's own ids only, read from the page itself
_IDS = "|".join(sorted(set(re.findall(r'id="([a-z][\w-]*)"',
                                     (Path(__file__).parent / "index.html").read_text(encoding="utf-8"))),
                       key=len, reverse=True))
_PART = rf"(?:#(?:{_IDS})|{_TAG}(?:{_ATTR}|\.(?:pick-one|pick-group|quiet|link|job-stop))*)"
_WHERE = re.compile(rf"{_PART}(?: {_PART})?")


def clean(event) -> dict | None:
    """One step as the page sent it, in the shape above, or None."""
    if not isinstance(event, dict) or event.get("do") not in DOINGS:
        return None
    out = {"do": event["do"]}
    at = event.get("at")
    if isinstance(at, str) and len(at) <= 120 and _WHERE.fullmatch(at):
        out["at"] = at
    for key in ("n", "tab", "chars"):
        value = event.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 100000:
            out[key] = value
    if out["do"] == "page error" and isinstance(event.get("msg"), str):
        # a script's own error, its words cut short; digits go, in case one carried a figure
        out["msg"] = re.sub(r"\d", "#", event["msg"])[:200]
    return out


def reason(text: str) -> str:
    """ytax-paperwork's own reason for a file, with nothing of the file's in it: a reason that names a
    file in `redacted/` is said without the name, and digits go."""
    text = str(text or "")
    if "redacted/" in text:
        return "a file in redacted that ytax-paperwork did not write"
    return re.sub(r"\d", "#", text)[:200]


def rules_line(rules: dict) -> dict:
    """The rules, counted; ytax-paperwork's own labels and patterns by name."""
    from .. import library
    names = {lab["name"].casefold() for lab in library.LABELS}
    known = {p["regex"]: p["id"] for p in library.PATTERNS}
    if "unreadable_at" in rules:          # the file could not be read: where, never what
        return {"unreadable": rules["unreadable_at"]}
    line = {"strings": len(rules.get("literals", [])),
            "kept": len(rules.get("keep", [])),      # strings left printed: counted, never named
            "labels": sorted(x for x in rules.get("labels", []) if x.casefold() in names),
            "own_labels": len([x for x in rules.get("labels", []) if x.casefold() not in names]),
            "patterns": sorted(known[x] for x in rules.get("patterns", []) if x in known),
            "own_patterns": len([x for x in rules.get("patterns", []) if x not in known])}
    if rules.get("blackout_unreadable_pictures"):
        line["blackout_unreadable_pictures"] = True
    return line


def job_line(what: str, status: str, suggestions: list, report: list, markdown: dict | None) -> dict:
    """What a long step did, counted."""
    line = {"do": "job ended", "what": what, "status": status}
    if status != "done":
        return line
    if what == "find":
        line["found"] = dict(collections.Counter(s.get("rule") or "" for s in suggestions))
    elif what == "make":
        line["files"] = dict(collections.Counter(str(f.get("status")) for f in report))
        line["reasons"] = dict(collections.Counter(reason(f.get("reason")) for f in report if f.get("reason")))
        line["suffixes"] = dict(collections.Counter(Path(str(f.get("original") or "")).suffix.lower() for f in report))
        for key in ("flattened", "untagged"):
            line[key] = sum(1 for f in report if f.get(key))
        # pictures to take out still drawn in a copy, counted: blank ones, and ones that show
        left = [x for f in report for x in f.get("pictures_left") or []]
        if left:
            line["pictures_left"] = {"blank": sum(1 for x in left if x.get("blank")),
                                     "showing": sum(1 for x in left if not x.get("blank"))}
    elif what == "markdown" and markdown:
        line["runs"] = [{"source": r.get("source"), "written": len([f for f in r.get("files", []) if f.get("md")]),
                         "not": len([f for f in r.get("files", []) if not f.get("md")]),
                         "no_copy": len(r.get("no_copy", []))} for r in markdown.get("runs", [])]
    return line


class Steps:
    """The steps of this run of the page; held until a working folder is chosen, then kept there."""

    def __init__(self):
        self.started = time.monotonic()
        self.held: list = []
        self.lock = threading.Lock()

    def add(self, folder: Path | None, events: list) -> int:
        return self._keep(folder, [e for e in (clean(x) for x in events or []) if e])

    def add_line(self, folder: Path | None, line: dict) -> None:
        """A line ytax-paperwork itself made (a job's outcome, the rules counted)."""
        self._keep(folder, [line])

    def _keep(self, folder: Path | None, lines: list) -> int:
        when = round(time.monotonic() - self.started, 1)
        lines = [dict(x, t=when) for x in lines]
        with self.lock:
            self.held += lines
            if folder is None:
                return len(lines)
            lines, self.held = self.held, []
            try:
                with (Path(folder) / STEPS).open("a", encoding="utf-8") as out:
                    out.writelines(json.dumps(x, ensure_ascii=True) + "\n" for x in lines)
            except OSError:
                pass                       # a step not kept is never a reason to stop the page
        return len(lines)


def report(folder: Path, version: str) -> Path:
    """Every step kept in `folder`, with this program's version, written into one file in the
    working folder for a person to send. Returns the file."""
    folder = Path(folder)
    steps = []
    for filename in (_LEGACY_STEPS, STEPS):
        try:
            lines = (folder / filename).read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                steps.append(json.loads(line))
            except ValueError:
                continue
    data = {"version": version, "system": f"{platform.system()} {platform.release()}",
            "made": datetime.datetime.now().isoformat(timespec="seconds"), "steps": steps}
    out = folder / f"ytax-paperwork-steps-report-{datetime.datetime.now():%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps(data, indent=1, ensure_ascii=True) + "\n", encoding="utf-8")
    return out
