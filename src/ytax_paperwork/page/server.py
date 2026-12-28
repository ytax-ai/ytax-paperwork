# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""ytax-paperwork's local page: a working folder, its `originals/`, the identifiers to hide
(`pii-rules.json`), the redacted copies written into `redacted/`, and their Markdown in
`redacted-md/` (or the originals' in `originals-md/`).

Finding, copying and Markdown each run as a job beside the page (`Job`): the page asks how far it
is and can stop it between two files; nothing else can be started or changed while one runs.

Served on 127.0.0.1 only, to a page that carries this run's token; nothing is fetched from or sent
to anywhere else. The documents, the rules and the report stay in the working folder.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from copy import deepcopy
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .. import library, redact, review
from ..markdown import OUT as MARKDOWN_OUT
from ..markdown import markdown_folders
from ..words import OcrDamaged
from . import folder_picker
from . import steps as _steps
from .folders import FolderError, resolve_folder, windows_form, wsl_unc
from .own_person import OwnPersonServer

PAGE = Path(__file__).parent
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8")}


# what the rules file says about the pictures OCR reads no words in (`redact.Rules`), kept
# through every save the page makes
PICTURE_SETTINGS = ("blackout_unreadable_pictures",)


class RulesUnreadable(ValueError):
    """The rules file is there and cannot be read: nothing is saved over it."""


def unreadable(why: Exception) -> tuple[str, str]:
    """What is wrong with a rules file that cannot be read, and where, for the page and the steps
    record: never what the file holds."""
    if isinstance(why, json.JSONDecodeError):
        at = f"line {why.lineno}, column {why.colno}"
        said = f"it is not valid JSON at {at} ({why.msg})"
    elif isinstance(why, UnicodeDecodeError):
        at, said = "encoding", "it is not UTF-8 text"
    elif isinstance(why, OSError):
        at, said = "open", f"it cannot be opened ({why.strerror})"
    else:
        at, said = "shape", "it is not a set of rules (the file does not begin with {)"
    return (f"{redact.RULES_NAME} is in the working folder, and {said}. ytax-paperwork leaves it as it "
            f"is and saves nothing over it: correct it in a text editor (a missing quote or comma "
            f"is the usual cause), then choose the folder again.", at)


# the person stopped a job: raised from its progress calls, between two files or two pages
Stopped = redact.Stopped


class Job:
    """One of the page's long steps (`find`, `make`, `markdown`), run on its own thread."""

    def __init__(self, what: str):
        self.what = what
        self.status = "running"                   # then "done", "stopped" or "failed"
        self.done, self.of, self.file, self.error = 0, 0, "", ""
        self.stage, self.page, self.pages = "", 0, 0    # within the file (`redact.STAGES`)
        self.stopping = threading.Event()

    def progress(self, done: int, of: int, name) -> None:
        if self.stopping.is_set():
            raise Stopped
        self.done, self.of, self.file = done, of, Path(str(name)).as_posix()
        self.stage, self.page, self.pages = "", 0, 0

    def part(self, stage: str, done: int, of: int) -> None:
        """Where the file is: a stage, and the page within it (0 of 0 for a one-step stage). A
        Stop is taken here too, at the next page: that file's copy is not written."""
        if self.stopping.is_set():
            raise Stopped
        self.stage, self.page, self.pages = stage, done, of

    def view(self) -> dict:
        return {"what": self.what, "status": self.status, "done": self.done, "of": self.of,
                "file": self.file, "error": self.error, "stage": self.stage, "page": self.page,
                "pages": self.pages, "stopping": self.stopping.is_set()}


class State:
    def __init__(self, suggested: Path | None):
        self.folder: Path | None = None          # asked on every start
        self.suggested = suggested
        self.lock = threading.Lock()
        self.suggestions: list = []
        self.suggest_hint = ""
        self.not_read: list = []                 # the originals the last search could not read
        self.review: dict | None = None
        self.review_error = ""
        self.review_rules: dict | None = None
        self.markdown: dict | None = None
        self.job: Job | None = None
        self.seen = time.monotonic()             # the page's last request
        self.quit = threading.Event()            # "Close ytax-paperwork" on the page
        self.steps = _steps.Steps()              # what was done on the page (`steps.py`)

    def busy(self) -> bool:
        return self.job is not None and self.job.status == "running"

    def settle(self, seconds: float) -> bool:
        """Wait up to `seconds` for a running job to end (Close tells it to stop); whether it did."""
        end = time.monotonic() + seconds
        while self.busy() and time.monotonic() < end:
            time.sleep(0.1)
        return not self.busy()

    def start(self, what: str, work, finish) -> None:
        """Run `work(job)` on a thread; `finish(result)` is applied under the lock when it ends."""
        job = self.job = Job(what)
        folder = self.folder

        def ended():
            report = redact.read_report(folder).get("files", []) if what == "make" else []
            self.steps.add_line(folder, _steps.job_line(what, job.status, self.suggestions, report, self.markdown))

        def run():
            try:
                result = work(job)
            except Stopped:
                with self.lock:
                    job.status = "stopped"
                    ended()
                return
            except OcrDamaged as why:
                with self.lock:
                    job.status, job.error = "failed", str(why)
                    ended()
                return
            except Exception as exc:
                # Never a traceback: it could carry a document's text or a rule's value.
                with self.lock:
                    job.status, job.error = "failed", f"it could not be done ({type(exc).__name__})"
                    ended()
                return
            with self.lock:
                finish(result)
                job.status, job.done = "done", job.of
                ended()
        threading.Thread(target=run, daemon=True).start()

    # --- the rules file, in the working folder ---------------------------------------------
    @property
    def rules_path(self) -> Path:
        return self.folder / redact.RULES_NAME

    def rules(self) -> dict:
        """The rules the page shows. A file that is there and cannot be read gives none, and
        `unreadable`: what is wrong and where, said on the page, never taken as no rules."""
        try:
            data = json.loads(self.rules_path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                raise TypeError("not an object")
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError, TypeError) as why:     # UnicodeDecodeError is a ValueError
            said, at = unreadable(why)
            return {"configured": False, "literals": [], "patterns": [], "labels": [], "keep": [],
                    "unreadable": said, "unreadable_at": at}
        return {"configured": data.get("configured") is True,
                "literals": [x for x in data.get("literals", []) if isinstance(x, str)],
                "patterns": [x for x in data.get("patterns", []) if isinstance(x, str)],
                "labels": [x for x in data.get("labels", []) if isinstance(x, str)],
                "keep": [x for x in data.get("keep", []) if isinstance(x, str)],
                **{key: data.get(key) is True for key in PICTURE_SETTINGS}}

    def save_rules(self, literals: list, patterns: list, labels: list, keep: list = (),
                   settings: dict | None = None) -> dict:
        """`settings`: `PICTURE_SETTINGS` as the page sets them; one not given keeps what the
        file says."""
        held = self.rules()
        if "unreadable" in held:
            raise RulesUnreadable(held["unreadable"])
        settings = {key: (settings or {}).get(key, held[key]) is True for key in PICTURE_SETTINGS}
        literals = [str(x).strip() for x in literals if str(x).strip()]
        patterns = [str(x) for x in patterns if str(x)]
        labels = [" ".join(str(x).split()) for x in labels if str(x).strip()]
        # a string ticked again as one of the person's own is hidden again: no longer kept
        hidden = {x.casefold() for x in literals}
        keep = [str(x).strip() for x in keep if str(x).strip() and str(x).strip().casefold() not in hidden]
        if literals or patterns or labels:
            redact.parse_rules({"literals": literals, "patterns": patterns, "labels": labels, "keep": keep},
                               require_configured=False)
        data = {"configured": bool(literals or patterns or labels),
                "literals": list(dict.fromkeys(literals)), "patterns": list(dict.fromkeys(patterns)),
                "labels": list(dict.fromkeys(labels)), "keep": list(dict.fromkeys(keep))}
        data.update({key: True for key, on in settings.items() if on})
        self.rules_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        self.steps.add_line(self.folder, dict(_steps.rules_line(data), do="rules saved"))
        return data

    # --- what the page shows ----------------------------------------------------------------
    def view(self) -> dict:
        if self.folder is None:
            return {"folder": None, "suggested": str(self.suggested) if self.suggested else ""}
        rules = self.rules()
        compiled = [re.compile(p, re.IGNORECASE) for p in rules["patterns"]]
        labels = [library.label(x) for x in rules["labels"]]
        from ..suggest import covered

        kept = {x.casefold() for x in rules["keep"]}

        def by_rule(s: dict, value: str) -> bool:
            # a pattern matching all of it, or a label rule for its caption (not a payer's)
            return covered(value, [], compiled) or (
                s["whose"] != "the payer's" and s["rule"].startswith("label:")
                and any(lab["compiled"].search(s["caption"]) for lab in labels))

        def cover(s: dict, value: str) -> dict:
            """How the rules treat one value: `by_string` (one of the person's own), `by_rule` (a
            label or a pattern finds it), `kept` (unticked: a rule finds it and it is left
            printed), and `covered` (it is hidden when the copies are made)."""
            string = covered(value, rules["literals"], [])
            rule = by_rule(s, value)
            keep = value.strip().casefold() in kept
            return {"value": value, "by_string": string, "by_rule": rule, "kept": keep and not string,
                    "covered": string or (rule and not keep)}
        report = redact.read_report(self.folder)
        return {
            "folder": str(self.folder),
            "windows": windows_form(self.folder) or wsl_unc(self.folder),
            "originals": [{"name": redact.original_name(self.folder, p),
                           "scan": p.suffix.lower() in redact.IMAGE_SUFFIXES}
                          for p in redact.originals(self.folder)],
            "rules": rules,
            "library": {"patterns": [{k: p[k] for k in ("id", "name", "example", "regex")}
                                     for p in library.PATTERNS],
                        "labels": [{k: lab[k] for k in ("id", "name")} for lab in library.LABELS]},
            "suggestions": [dict(s, **{k: v for k, v in cover(s, s["value"]).items() if k != "value"},
                                 variants=[cover(s, v) for v in s["variants"]])
                            for s in self.suggestions],
            "not_read": self.not_read,
            "suggest_hint": self.suggest_hint,
            "review": self.review,
            "review_error": self.review_error,
            "review_rules": self.review_rules,
            "report": report.get("files", []),
            "copies": len([f for f in report.get("files", []) if f.get("status") in ("written", "copied")]),
            "copied_over": len([f for f in report.get("files", []) if f.get("status") == "copied"]),
            "markdown": self.markdown,
            "markdown_out": dict(MARKDOWN_OUT),
            "job": self.job.view() if self.job else None,
        }


def _handler(state: State, token: str):
    class Handler(BaseHTTPRequestHandler):
        expected_host = ""

        def log_message(self, *args):              # nothing about a person's files on a console
            pass

        def _send(self, status: int, body: bytes, kind: str):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; connect-src 'self'; img-src 'self'; "
                             "frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: dict):
            self._send(status, json.dumps(data).encode("utf-8"), "application/json")

        def _allowed(self) -> bool:
            # another site's page can reach 127.0.0.1 too: only this page, with this run's token
            if self.headers.get("Host") != type(self).expected_host:
                return False
            url = urlparse(self.path)
            if url.path.startswith("/api/"):
                return secrets.compare_digest(self.headers.get("X-Token", ""), token)
            return url.path not in ("/",) or parse_qs(url.query).get("t", [""])[0] == token

        def do_GET(self):
            state.seen = time.monotonic()
            if not self._allowed():
                self._send(403, b"Open the address ytax-paperwork printed when it started.", "text/plain")
                return
            route = urlparse(self.path).path
            if route in STATIC:
                name, kind = STATIC[route]
                self._send(200, (PAGE / name).read_bytes(), kind)
            elif route == "/api/state":
                with state.lock:
                    self._json(200, state.view())
            elif route in ("/api/review/preview", "/api/suggest/preview"):
                from ..detection import preview
                query = parse_qs(urlparse(self.path).query)
                name = query.get("file", [""])[0]
                with state.lock:
                    folder, reviewed, suggestions = state.folder, state.review, state.suggestions
                try:
                    if folder is None:
                        raise ValueError
                    index = int(query.get("page", ["0"])[0])
                    if index < 0:
                        raise ValueError
                    if route == "/api/suggest/preview":
                        place = next((p for s in suggestions for p in s["places"]
                                      if p["file"] == name and p["page"] == index), None)
                        if place is None:
                            raise ValueError
                        reviewed = {name: place}
                    if reviewed is None:
                        raise ValueError
                    path = review.checked_original(folder, reviewed, name)
                    image = preview(path, index)
                except (IndexError, EOFError, OSError, ValueError, RuntimeError, redact.ReviewRequired):
                    self._json(400, {"error": "That page could not be opened. Check the page number or run Find again."})
                else:
                    self._send(200, image, "image/png")
            else:
                self._send(404, b"Not found.", "text/plain")

        def do_POST(self):
            state.seen = time.monotonic()
            if not self._allowed() or self.headers.get("Content-Type") != "application/json":
                self._send(403, b"Not allowed.", "text/plain")
                return
            route = urlparse(self.path).path
            try:
                data = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            except ValueError:
                data = None
            if not isinstance(data, dict):
                self._json(400, {"error": "That request could not be read."})
                return
            if route == "/api/folder/pick":
                # the Windows picker waits on a person: held outside the page's lock
                start = ""
                if state.folder is not None:
                    start = windows_form(state.folder) or wsl_unc(state.folder) or (
                        str(state.folder) if os.name == "nt" else "")
                try:
                    chosen = folder_picker.pick_folder(start)
                except folder_picker.PickerUnavailable as why:
                    self._json(409, {"unavailable": str(why)})
                    return
                self._json(200, {"path": chosen, "cancelled": chosen is None})
                return
            if route == "/api/steps":
                # kept while a job runs too: the steps are what shows how the page got there
                events = data.get("events") if isinstance(data.get("events"), list) else []
                self._json(200, {"kept": state.steps.add(state.folder, events[:500])})
                return
            if route == "/api/steps/report":
                if state.folder is None:
                    self._json(409, {"error": "Choose the working folder first."})
                    return
                from .. import __version__
                out = _steps.report(state.folder, __version__)
                self._json(200, {"path": windows_form(out) or str(out)})
                return
            with state.lock:
                if route == "/api/quit":
                    if state.busy():
                        state.job.stopping.set()
                    state.quit.set()
                    self._json(200, {"closed": True})
                    return
                if route == "/api/job/stop":
                    if state.busy():
                        state.job.stopping.set()
                    self._json(200, state.view())
                    return
                if state.busy():
                    self._json(409, {"error": "ytax-paperwork is still working: wait for it, or stop it."})
                    return
                if route == "/api/folder":
                    try:
                        chosen = resolve_folder(str(data.get("path") or ""))
                        (chosen / redact.ORIGINALS).mkdir(parents=True, exist_ok=True)
                        (chosen / redact.REDACTED).mkdir(parents=True, exist_ok=True)
                    except FolderError as why:
                        self._json(400, {"error": str(why)})
                        return
                    except OSError as why:
                        self._json(400, {"error": f"That folder cannot be used: {why.strerror}."})
                        return
                    state.folder, state.suggestions, state.markdown, state.job = chosen, [], None, None
                    state.not_read, state.suggest_hint = [], ""
                    state.review, state.review_error, state.review_rules = None, "", None
                    try:
                        state.review = review.load(chosen)
                    except (OSError, ValueError):
                        state.review_error = "The review file could not be read. Find private information again."
                    import collections
                    state.steps.add_line(chosen, {"do": "folder chosen", "originals": dict(collections.Counter(
                        p.suffix.lower() for p in redact.originals(chosen))), "rules": _steps.rules_line(state.rules())})
                    self._json(200, state.view())
                    return
                if state.folder is None:
                    self._json(409, {"error": "Choose the working folder first."})
                    return
                if route == "/api/rules":
                    try:
                        latest = state.rules() if data.get("patch") is True else {}
                        state.save_rules(*[data.get(key, latest.get(key)) or []
                                           for key in ("literals", "patterns", "labels", "keep")],
                                         {key: data[key] is True for key in PICTURE_SETTINGS if key in data})
                    except RulesUnreadable as why:
                        self._json(409, {"error": str(why)})
                        return
                    except (ValueError, re.error) as why:
                        self._json(400, {"error": f"Those rules cannot be used: {why}"})
                        return
                    self._json(200, state.view())
                elif route == "/api/detect":
                    folder = state.folder
                    previous = state.review or {}
                    try:
                        rules = review.redaction_rules(folder, allow_missing=True)
                    except (OSError, ValueError, re.error) as why:
                        self._json(400, {"error": f"{redact.RULES_NAME} cannot be used: {why}"})
                        return

                    used = {"literals": len(rules.literals), "patterns": rules.sources, "labels": rules.labels}

                    def locate(job):
                        files = review.find(folder, previous, job.progress,
                                            lambda i, total: job.part("reading its pages", i, total), rules=rules)
                        review.save(folder, files)
                        return files

                    def show_findings(files):
                        state.review, state.review_error = files, ""
                        state.review_rules = used

                    state.start("detect", locate, show_findings)
                    self._json(200, state.view())
                elif route in ("/api/review/decision", "/api/review/mark", "/api/review/confirm-empty"):
                    if state.review is None:
                        self._json(409, {"error": "Find private information first."})
                        return
                    files = deepcopy(state.review)
                    try:
                        if route == "/api/review/decision":
                            review.decide(files, data.get("ids"), data.get("action"))
                        elif route == "/api/review/confirm-empty":
                            name = data.get("file")
                            confirmed = data.get("confirmed")
                            if not isinstance(name, str) or type(confirmed) is not bool:
                                raise ValueError("Open the original you reviewed.")
                            review.checked_original(state.folder, files, name)
                            review.confirm_empty(files[name], confirmed)
                        else:
                            from ..words import page_count
                            name, index = data.get("file"), data.get("page")
                            if not isinstance(name, str) or type(index) is not int or index < 0:
                                raise ValueError("Open a page before marking an area.")
                            path = review.checked_original(state.folder, files, name)
                            if index >= page_count(path):
                                raise ValueError("That page could not be opened.")
                            review.mark(files, name, index, data.get("box"), data.get("id"))
                        review.save(state.folder, files)
                    except (OSError, RuntimeError):
                        self._json(400, {"error": "The review could not be saved."})
                        return
                    except ValueError as why:
                        self._json(400, {"error": str(why)})
                        return
                    state.review = files
                    self._json(200, state.view())
                elif route == "/api/suggest":
                    from ..suggest import suggest
                    folder = state.folder
                    try:
                        rules = review.redaction_rules(folder, allow_missing=True)
                    except (OSError, ValueError, re.error) as why:
                        self._json(400, {"error": f"{redact.RULES_NAME} cannot be used: {why}"})
                        return
                    if not (rules.labels or rules.patterns):
                        state.suggestions, state.not_read = [], []
                        state.suggest_hint = "Tick a label or a pattern first."
                        self._json(200, state.view())
                        return
                    state.suggest_hint = ""

                    def found(job):
                        skipped: list = []
                        return suggest(redact.originals(folder), skipped=skipped, rules=rules, folder=folder, locate=True, on_file=lambda d, o, p: (
                            job.progress(d, o, redact.original_name(folder, p)))), skipped

                    def keep(result):
                        state.suggestions = [{"value": s.value, "kind": s.kind, "whose": s.whose,
                                              "caption": s.caption, "files": s.files,
                                              "variants": s.variants, "rule": s.rule, "places": s.places} for s in result[0]]
                        state.not_read = result[1]
                    state.start("find", found, keep)
                    self._json(200, state.view())
                elif route == "/api/redact":
                    held = state.rules()
                    error = state.review_error or held.get("unreadable")
                    if error:
                        self._json(409, {"error": error})
                        return
                    has_rules = held["literals"] or held["patterns"] or held["labels"]
                    if not has_rules and state.review is None:
                        self._json(400, {"error": "Add at least one thing to hide first."})
                        return
                    try:
                        rules = review.redaction_rules(state.folder, allow_missing=state.review is not None)
                    except (OSError, ValueError, re.error) as why:
                        self._json(400, {"error": f"{redact.RULES_NAME} cannot be used: {why}"})
                        return
                    folder = state.folder
                    only = data.get("only")
                    if only is not None:
                        names = {redact.original_name(folder, p) for p in redact.originals(folder)}
                        if (not isinstance(only, list) or not only
                                or any(not isinstance(x, str) or x not in names for x in only)):
                            self._json(400, {"error": "Tick the originals to write again: each one in originals."})
                            return
                    options = {"reviewed": state.review} if state.review is not None else {}
                    state.start("make", lambda job: redact.redact_folder(
                        folder, rules, on_file=job.progress, on_part=job.part, only=only, **options), lambda result: None)
                    self._json(200, state.view())
                elif route == "/api/markdown":
                    which = data.get("sources") or []
                    if (not isinstance(which, list) or not which
                            or any(s not in MARKDOWN_OUT for s in which)):
                        self._json(400, {"error": "Tick the copies, the originals, or both."})
                        return
                    folder = state.folder
                    state.markdown = None

                    def written(result):
                        state.markdown = result
                    state.start("markdown", lambda job: markdown_folders(folder, which, on_file=job.progress),
                                written)
                    self._json(200, state.view())
                else:
                    self._json(404, {"error": "Not found."})

    return Handler


def close_when_left(server, idle: float = 300.0, every: float = 5.0) -> None:
    """Shut `server` down once the page asks it to, or once no page has asked anything for `idle`
    seconds with no job running (the page asks every 30 s while it is open): for a ytax-paperwork that
    has no window of its own to close."""
    state = server.state

    def watch():
        while not state.quit.wait(every):
            if not state.busy() and time.monotonic() - state.seen > idle:
                break
        server.shutdown()
    threading.Thread(target=watch, daemon=True).start()


def make_server(folder: Path | None = None, port: int = 0):
    """The server and the address to open (with this run's token)."""
    token = secrets.token_urlsafe(24)
    state = State(Path(folder) if folder else None)
    handler = _handler(state, token)
    server = OwnPersonServer(("127.0.0.1", port), handler)
    handler.expected_host = f"127.0.0.1:{server.server_address[1]}"
    server.state = state
    return server, f"http://{handler.expected_host}/?t={token}", token
