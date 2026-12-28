# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""ytax-paperwork: tax documents (PDF or image) -> identifiers hidden, and layout-keeping Markdown.

    ytax-paperwork                       (no arguments: the page, as `ytax-paperwork page`)
    ytax-paperwork-gui                   (the page with no console window; it ends once the page closes)
    ytax-paperwork FILE... [--out FOLDER] [--ocr auto|always|never] [--dpi 200]
    ytax-paperwork FOLDER [--out FOLDER] ...
    ytax-paperwork page [--folder FOLDER] [--port PORT] [--no-browser]
    ytax-paperwork find --folder FOLDER [--ocr auto|always|never] [--progress]
    ytax-paperwork redact --folder FOLDER [--progress]
    ytax-paperwork markdown --folder FOLDER [--from redacted|originals|both] [--progress]
    ytax-paperwork transcribe --out FOLDER [--progress] FILE...

`page` opens the local page for a working folder: find what to hide in its `originals/`, write
the redacted copies into its `redacted/` (see `redact.py`), and their Markdown into `redacted-md/`
(see `markdown.py`). `find`, `redact` and `markdown` do the page's steps from a command line or
for another program on this computer: `find` prints what it found to
hide in the folder's originals, `redact` makes the copies with the folder's `pii-rules.json`,
`markdown` writes the copies' Markdown (`--from originals`: the originals', into `originals-md/`;
`--from both`: each, as `{"runs": [...]}`);
`transcribe` writes the Markdown of each FILE as FOLDER/<n>.md, n its place in the list (from 0),
for the other program to move where it wants it. Each prints one JSON object on its standard
output and nothing else.

Each FILE becomes FOLDER/<name>.md (default FOLDER: `transcribed` beside the first file). A FOLDER
given instead (`originals`) is read whole, its subfolders too, and each file keeps its place:
`originals/1099/bank.pdf` becomes `<out>/1099/bank.md` (default out: `<folder>-md` beside that
folder, `originals-md`). Everything runs on this computer; nothing is sent anywhere.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
from pathlib import Path

from . import __version__
from .layout import document_markdown
from .words import IMAGE_SUFFIXES, OcrDamaged, OcrUnavailable, read_pages


def transcribe(path: Path, out_dir: Path, ocr: str = "auto", dpi: int = 200) -> Path:
    pages = read_pages(path, ocr=ocr, dpi=dpi)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / (path.stem + ".md")
    target.write_text(document_markdown(pages, path.name), encoding="utf-8")
    return target


_TEXT_BROWSERS = {"www-browser", "links", "elinks", "lynx", "w3m"}


def _open_browser(url: str) -> None:
    """The page in the person's browser. On Linux beside the server, not before it: Python waits for some
    browsers to end (one that BROWSER names), and the page has to answer meanwhile. Nothing is opened with
    no desktop, or when the browser is a text one, which would take over the terminal: the address is
    printed."""
    import webbrowser
    if not sys.platform.startswith("linux"):
        webbrowser.open(url)
    elif any(os.environ.get(name) for name in ("BROWSER", "DISPLAY", "WAYLAND_DISPLAY")):
        try:
            chosen = webbrowser.get()
        except webbrowser.Error:
            return
        if os.path.basename(getattr(chosen, "name", "")) not in _TEXT_BROWSERS:
            threading.Thread(target=chosen.open, args=(url,), daemon=True).start()


def page(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="ytax-paperwork page", description="The local redaction page.")
    ap.add_argument("--folder", type=Path, help="the working folder to offer first")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--close-when-left", action="store_true",
                    help="end once the page is closed (Close ytax-paperwork, or no page for 5 minutes)")
    args = ap.parse_args(argv)
    from .page.server import close_when_left, make_server
    server, url, _ = make_server(args.folder, args.port)
    print(f"ytax-paperwork page: {url}", flush=True)
    if args.close_when_left:
        close_when_left(server)
    else:
        print("Close this window (or press Ctrl+C) to stop it.", flush=True)
    if not args.no_browser:
        _open_browser(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    if args.close_when_left:
        # a job told to stop at Close ends at its next file; the record says the page closed
        state = server.state
        state.steps.add_line(state.folder, {"do": "page closed", "job stopped": state.settle(30)})
    return 0


def _print_json(data: dict) -> None:
    # ASCII only: a Windows console's code page cannot print every name, and the JSON says it anyway
    sys.stdout.write(json.dumps(data, ensure_ascii=True) + "\n")
    sys.stdout.flush()


def _progress(enabled: bool):
    """`--progress`: one JSON line per file before the answer, `{"progress": {done, of, file}}`."""
    if not enabled:
        return None
    return lambda done, of, name: _print_json({"progress": {"done": done, "of": of,
                                                             "file": Path(str(name)).as_posix()}})


def gui() -> int:
    """`ytax-paperwork-gui`: the page with no console window (Windows runs it with pythonw, which has
    no standard output); it ends once the page is closed."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    code = page(["--close-when-left"] + sys.argv[1:])
    _leave(code)
    return code


def _leave(code: int) -> None:
    """End the process now, past Python's own teardown: with no window, nothing else shows it is
    still running (seen 2026-10-27 and -28: ytax-paperwork-gui left running after Close on Windows
    once its page had closed, its server already shut)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError, AttributeError):
            pass
    os._exit(code)


def find(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="ytax-paperwork find",
                                 description="What to hide in a working folder's originals, as JSON.")
    ap.add_argument("--folder", type=Path, required=True)
    ap.add_argument("--ocr", choices=("auto", "always", "never"), default="auto")
    ap.add_argument("--progress", action="store_true", help="a JSON line per file before the answer")
    ap.add_argument("--occurrences", action="store_true",
                    help="return page rectangles for findings from the folder's rules")
    args = ap.parse_args(argv)
    from . import redact, review
    from .suggest import suggest
    try:
        rules = review.redaction_rules(args.folder, allow_missing=True)
    except (OSError, ValueError, re.error) as why:
        _print_json({"error": f"{redact.RULES_NAME} cannot be used: {why}"})
        return 2
    skipped: list = []
    sources = redact.originals(args.folder)
    report = _progress(args.progress)
    if args.occurrences:
        from . import detection

        found = []
        for i, path in enumerate(sources):
            name = redact.original_name(args.folder, path)
            if report:
                report(i, len(sources), name)
            try:
                found.extend(dict(vars(item), file=name) for item in detection.scan(
                    path, include_ocr=args.ocr != "never", always_ocr=args.ocr == "always", rules=rules))
            except (OSError, RuntimeError, ValueError, redact.ReviewRequired):
                skipped.append(name)
            except OcrDamaged as why:
                _print_json({"error": str(why)})
                return 2
        _print_json({"occurrences": found, "not_read": skipped})
        return 0
    try:
        found = suggest(sources, ocr=args.ocr, skipped=skipped, rules=rules, folder=args.folder,
                        on_file=(lambda d, o, p: report(d, o, redact.original_name(args.folder, p))) if report else None)
    except OcrDamaged as why:
        _print_json({"error": str(why)})
        return 2
    _print_json({"suggestions": [{"value": s.value, "kind": s.kind, "whose": s.whose,
                                  "caption": s.caption, "files": s.files,
                                  "variants": s.variants, "rule": s.rule}
                                 for s in found],
                 "not_read": skipped,
                 **({"note": "Tick a label or a pattern first."} if not (rules.labels or rules.patterns) else {})})
    return 0


def redact_command(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="ytax-paperwork redact",
                                 description="Redacted copies of a working folder's originals.")
    ap.add_argument("--folder", type=Path, required=True)
    # an older caller may still send it; every picture is read (or taken out) now
    ap.add_argument("--allow-images", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--progress", action="store_true", help="a JSON line per file before the answer")
    args = ap.parse_args(argv)
    from . import redact, review
    try:
        reviewed = review.load(args.folder)
        rules = review.redaction_rules(args.folder, allow_missing=reviewed is not None)
    except (OSError, ValueError) as why:
        _print_json({"error": f"The redaction rules or review could not be used: {why}"})
        return 2
    options = {"reviewed": reviewed} if reviewed is not None else {}
    report = redact.redact_folder(args.folder, rules, on_file=_progress(args.progress), **options)
    keep = ("original", "status", "reason", "output", "kind", "pages", "redactions",
            "picture_pages", "pictures_taken_out_pages", "partly_hidden_pages")
    _print_json({"files": [{k: f[k] for k in keep if k in f} for f in report.get("files", [])]})
    return 0


def markdown_command(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="ytax-paperwork markdown",
                                 description="Markdown of a working folder's redacted copies (or originals).")
    ap.add_argument("--folder", type=Path, required=True)
    ap.add_argument("--from", dest="source", choices=("redacted", "originals", "both"), default="redacted")
    ap.add_argument("--progress", action="store_true", help="a JSON line per file before the answer")
    args = ap.parse_args(argv)
    from .markdown import markdown_folder, markdown_folders
    if args.source == "both":
        _print_json(markdown_folders(args.folder, ["redacted", "originals"], on_file=_progress(args.progress)))
    else:
        _print_json(markdown_folder(args.folder, args.source, on_file=_progress(args.progress)))
    return 0


def transcribe_command(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="ytax-paperwork transcribe",
                                 description="Markdown of each file, as OUT/<n>.md, with a JSON answer.")
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--ocr", choices=("auto", "always", "never"), default="auto")
    ap.add_argument("--progress", action="store_true", help="a JSON line per file before the answer")
    args = ap.parse_args(argv)
    report = _progress(args.progress)
    args.out.mkdir(parents=True, exist_ok=True)
    files = []
    for n, path in enumerate(args.files):
        if report:
            report(n, len(args.files), path.name)
        name = f"{n}.md"
        try:
            pages = read_pages(path, ocr=args.ocr)
            (args.out / name).write_text(document_markdown(pages, path.name), encoding="utf-8")
            files.append({"file": str(path), "md": name})
        except OcrUnavailable:
            files.append({"file": str(path), "error": "OCR is not available in this ytax-paperwork"})
        except OcrDamaged as why:
            files.append({"file": str(path), "error": str(why)})
        except Exception as exc:
            # Never a traceback: it could carry the document's text.
            files.append({"file": str(path), "error": f"it could not be read ({type(exc).__name__})"})
    _print_json({"files": files})
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    for said in (sys.stdout, sys.stderr):
        # a name with a letter this computer's code page lacks is printed with a mark in its place; it
        # never ends the work (seen 2026-12-25, a folder named in Japanese)
        if hasattr(said, "reconfigure"):
            said.reconfigure(errors="replace")
    if not argv:
        return page([])                        # opened by a double-click, or with nothing to read
    if argv[:1] == ["page"]:
        return page(argv[1:])
    if argv[:1] in (["find"], ["suggest"]):
        return find(argv[1:])
    if argv[:1] == ["redact"]:
        return redact_command(argv[1:])
    if argv[:1] == ["markdown"]:
        return markdown_command(argv[1:])
    if argv[:1] == ["transcribe"]:
        return transcribe_command(argv[1:])
    ap = argparse.ArgumentParser(prog="ytax-paperwork", description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--ocr", choices=("auto", "always", "never"), default="auto")
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--version", action="version", version=f"ytax-paperwork {__version__}")
    args = ap.parse_args(argv)
    first = args.files[0].resolve()
    out_dir = args.out or (first.parent / f"{first.name}-md" if first.is_dir() else first.parent / "transcribed")
    jobs: list[tuple[Path, Path]] = []                 # (file, the folder its .md goes in)
    for given in args.files:
        if given.is_dir():
            for path in sorted(given.rglob("*")):
                rel = path.relative_to(given)
                if (path.is_file() and path.suffix.lower() in (".pdf", *IMAGE_SUFFIXES)
                        and not any(part.startswith((".", "~$")) for part in rel.parts)):
                    jobs.append((path, out_dir / rel.parent))
        else:
            jobs.append((given, out_dir))
    failed = 0
    for path, folder in jobs:
        if path.suffix.lower() not in (".pdf", *IMAGE_SUFFIXES):
            print(f"{path.name}: not a PDF or an image; skipped", file=sys.stderr)
            failed += 1
            continue
        try:
            target = transcribe(path, folder, args.ocr, args.dpi)
        except (OcrUnavailable, OcrDamaged) as why:
            print(f"{path.name}: {why}", file=sys.stderr)
            failed += 1
            continue
        print(f"{path.name} -> {target}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
