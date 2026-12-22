# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Markdown of a working folder's documents, for an AI assistant or another program to read.

`markdown_folder(folder, "redacted")` reads every copy in `<folder>/redacted/` and writes its
Markdown into `<folder>/redacted-md/`, each keeping its place (`redacted/1099/bank.pdf` becomes
`redacted-md/1099/bank.md`): what may be given to an AI assistant, an original copied over
unchanged included. An original with nothing in `redacted/` is named, never read in its place. `markdown_folder(folder, "originals")` reads `<folder>/originals/` into
`<folder>/originals-md/` instead: the person's own documents, unredacted, to stay on this
computer. `markdown_folders` makes both in one run. Nothing is ever written into `redacted/`
itself, and an original is read into `redacted-md/` only once it is copied over into `redacted/`.
"""
from __future__ import annotations

from pathlib import Path

from . import redact
from .layout import markdown_parts
from .words import OcrDamaged, OcrUnavailable, iter_pages, page_count

OUT = {"redacted": "redacted-md", "originals": "originals-md"}


def sources(folder: Path, source: str) -> list[Path]:
    """The files `source` holds in `folder`, in the order the page lists them."""
    if source == "originals":
        return redact.originals(folder)
    root = Path(folder) / redact.REDACTED
    if not root.is_dir():
        return []
    from . import review
    reviewed = review.load(Path(folder))
    eligible = None
    if reviewed is not None:
        eligible = set()
        rules_sha256 = review.rules_fingerprint(review.redaction_rules(Path(folder), allow_missing=True))
        for entry in redact.read_report(folder).get("files", []):
            name = entry.get("original")
            document = reviewed.get(name)
            if (entry.get("status") not in {"written", "copied"} or not document
                    or entry.get("review_sha256") != review.fingerprint(document)
                    or entry.get("rules_sha256") != rules_sha256):
                continue
            try:
                review.checked_original(Path(folder), reviewed, name)
                copy = root / entry["output"]
                if not copy.resolve().is_relative_to(root.resolve()) or redact._digest(copy) != entry.get("sha256"):
                    continue
            except (OSError, ValueError):
                continue
            eligible.add(entry["output"])
    return sorted((p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in redact.SUFFIXES
                   and not p.name.endswith(".pending.pdf")
                   and (eligible is None or p.relative_to(root).as_posix() in eligible)
                   and not any(part.startswith((".", "~$")) for part in p.relative_to(root).parts)),
                  key=lambda p: p.relative_to(root).as_posix().lower())


def markdown_folder(folder: Path, source: str = "redacted", on_file=None) -> dict:
    """Write the Markdown of every file in `source` (`redacted` or `originals`) into its folder in
    `OUT`; return `{"source", "out", "files": [{"file", "md"} | {"file", "error"}], "no_copy"}`.
    `on_file(done, of, name)` is called before each file, with its place in `source`."""
    if source not in OUT:
        raise ValueError(f"source must be one of {', '.join(OUT)}")
    folder = Path(folder)
    root = folder / (redact.ORIGINALS if source == "originals" else redact.REDACTED)
    out = folder / OUT[source]
    files = []
    paths = sources(folder, source)
    for done, path in enumerate(paths):
        name = path.relative_to(root).as_posix()
        if on_file is not None:
            on_file(done, len(paths), name)
        target = out / Path(name).with_suffix(".md")
        part = target.with_name(target.name + ".part")
        try:
            # a page at a time, into a file that is the Markdown only once every page is in
            target.parent.mkdir(parents=True, exist_ok=True)
            with part.open("w", encoding="utf-8") as fh:
                for text in markdown_parts(iter_pages(path), page_count(path), path.name):
                    fh.write(text)
            part.replace(target)
            files.append({"file": name, "md": target.relative_to(out).as_posix()})
        except OcrUnavailable:
            files.append({"file": name, "error": "OCR is not available in this ytax-paperwork"})
        except OcrDamaged as why:
            files.append({"file": name, "error": str(why)})
        except Exception as exc:
            # Never a traceback: it could carry the document's text.
            files.append({"file": name, "error": f"it could not be read ({type(exc).__name__})"})
        finally:
            part.unlink(missing_ok=True)
    no_copy = []
    if source == "redacted":
        written = {p.relative_to(root).as_posix() for p in paths}
        no_copy = [f["original"] for f in redact.read_report(folder).get("files", [])
                   if f.get("output") not in written and f.get("original")]
    return {"source": source, "out": OUT[source], "files": files, "no_copy": no_copy}


def markdown_folders(folder: Path, which: list[str], on_file=None) -> dict:
    """`markdown_folder` for each source in `which` in turn, as `{"runs": [...]}`; `on_file(done,
    of, name)` counts the files of every source together."""
    which = list(dict.fromkeys(which))
    if not which or any(s not in OUT for s in which):
        raise ValueError(f"sources must be some of {', '.join(OUT)}")
    sizes = [len(sources(folder, s)) for s in which]
    runs = []
    for i, source in enumerate(which):
        before = sum(sizes[:i])
        report = None if on_file is None else (lambda d, o, n, b=before: on_file(b + d, sum(sizes), n))
        runs.append(markdown_folder(folder, source, on_file=report))
    return {"runs": runs}
