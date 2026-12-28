# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Build ytax-paperwork's Windows package on its own, on Windows, with any Python 3.11 or later:

    python.exe windows\\build.py --out C:\\build\\ytax-paperwork [--sources DIR] [--commit SHA]
                                  [--allow-pending NAME] [--reuse-venv]
    python windows/build.py --sources-md          # SOURCES.md from third-party-sources.json, anywhere

Everything a run writes is under `--out`:

  1. venv:     <out>\\build-venv, a fresh virtual environment of the Python running this script;
               PyInstaller and ytax-paperwork itself (from this checkout, not editable) installed into
               it, every package at the version windows\\constraints.txt pins (wheels from PyPI)
  2. programs: PyInstaller over windows\\ytax-paperwork.spec into <out>\\dist\\ytax-paperwork:
               ytax-paperwork.exe (a console) and ytax-paperwork-gui.exe (no console window), one _internal\\
  3. folder:   <out>\\ytax-paperwork-<version>-windows-x64\\ = the programs + README.txt + VERSION.json
               (the version and the commit) + ytax-paperwork's own LICENSE, LICENSING.md and legal\\
               + licenses\\ (each bundled package's own license texts, kept in their places,
               Python's, PyInstaller's bootloader's) + THIRD-PARTY-NOTICES.txt (one line per
               package) + BUILD-ENVIRONMENT.txt (the Python and every package the build used)
               + SOURCES.md (where the source of each native and copyleft part is) and
               NATIVE-LIBRARIES.txt (every .dll and .pyd shipped, its component and its sha256):
               the versions shipped must be those third-party-sources.json names, and every native
               file must belong to one of its components (never FFmpeg)
  4. check:    the built ytax-paperwork.exe on a synthetic W-2 it makes here: its version, the redacted
               copy, the copy's Markdown (the name gone, the figures kept), the same page as a
               photo read by OCR; a name printed with a soft hyphen, split over two text blocks and
               drawn with a ligature, its pieces gone from the copy's text; and no other program of
               the project named in what is shipped
  5. release:  <out>\\release\\, made anew = ytax-paperwork-<version>-source.zip (the source the folder was built from, its commit in
               VERSION.json), the source of each copyleft component (third-party-sources.json:
               an archive from --sources, checked by its sha256, or a zip of the package's own files
               from the build venv), SOURCES.md, SHA256SUMS.txt, and last the package zip
               ytax-paperwork-<version>-windows-x64.zip, put there only once every source is. All of it
               is offered from the same place, at no charge, for as long as the package is offered
               (AGPL-3.0 section 6(d); LGPL-2.1 section 4; MPL-2.0 section 3.2). A source --sources
               does not hold, or one marked pending, is named in MISSING-SOURCES.txt, the
               package zip stays in <out>, and the run ends 3: the package is built and checked, the
               release is not complete. --allow-pending NAME releases with that pending source named
               in ALLOWED-PENDING.txt instead, a decision the licensor makes, never a default.

The source is a git checkout with nothing changed or added that is not committed, or a `git
archive` of a commit (its COMMIT file names it), such as the source zip unpacked: VERSION.json
names that commit, and --commit, if given, must be it (7 of its hex characters or more). Anything
else stops. From a checkout, the commit is exported into <out>\\source\\ (git archive: nothing
ignored or not committed) and that export's own windows\\build.py builds from it, so the programs
and the source zip are the commit's.

Each step says what it runs and stops plainly when something fails. Nothing is published.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import io
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import Callable, NamedTuple

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
PYINSTALLER = "pyinstaller==6.16.0"
# packages in the build venv that build the programs but are not inside them
BUILD_ONLY = {"pip", "setuptools", "wheel", "pyinstaller", "pyinstaller-hooks-contrib", "altgraph",
              "pefile", "pywin32-ctypes", "packaging"}
LICENSE_NAME = re.compile(r"(^|/)(licen[cs]e|copying|notice|authors|thirdpartynotices)[^/]*$"
                          r"|\.dist-info/licenses/", re.IGNORECASE)
# a package that ships no license text of its own gets one from windows\licenses (or the root)
SUPPLEMENTS = {"rapidocr": [HERE / "licenses" / "Apache-2.0.txt",
                            HERE / "licenses" / "PaddleOCR-NOTICE.txt"],
               "flatbuffers": [HERE / "licenses" / "Apache-2.0.txt"],
               "pymupdf": [REPO / "LICENSE"]}                         # AGPL-3.0, as its metadata says
# ytax-paperwork's own license documents, at the root of the folder and of the source
LEGAL = ["LICENSE", "LICENSING.md", "legal"]
# what builds the programs: the source offered beside the package
SOURCE = ["src", "windows", "linux", "pyproject.toml", "README.md", "CHANGELOG.md", "SOURCES.md", "pii-rules-sample.json",
          *LEGAL]
CONSTRAINTS = HERE / "constraints.txt"
MANIFEST = HERE / "third-party-sources.json"
INCOMPLETE = 3          # main's exit code when the package is built but the release lacks a source
NAMES = re.compile(rb"ytax[-_ ]prep|dragon[t]ax", re.IGNORECASE)


class BuildStop(RuntimeError):
    pass


class Kind(NamedTuple):
    """What differs between the packages: this script's own (`WINDOWS`), and the one linux/build.py
    makes with the functions here."""
    name: str                            # the package's file name after the version
    exe: str                             # the command's file
    launchers: str                       # what the bootloader is in, as THIRD-PARTY-NOTICES.txt says it
    slash: str                           # a folder's mark in the texts a person reads
    title: str                           # as SOURCES.md calls the package
    folder: str                          # this repository's folder that builds it
    manifest: Path
    spec: Path
    sources: Path                        # SOURCES.md, as rendered from the manifest
    readme: str
    python_license: Callable[[], Path]   # the interpreter's own license text
    native: Callable[[Path], bool]       # is this file a native library
    source_zip: str                      # the names in the release folder
    sources_name: str
    sums_name: str

    def named_source(self, version: str) -> str:
        return self.source_zip.format(version=version)


def say(text: str) -> None:
    held = sys.stdout.encoding or "utf-8"      # a path may have letters this output cannot hold
    print(f"[build] {text}".encode(held, "replace").decode(held), flush=True)


def run(cmd: list, **kw) -> str:
    say(" ".join(str(c) for c in cmd))
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, encoding="utf-8",
                       errors="replace",
                       # some of these load the OCR runtime, which reports to its maker without it
                       env={**os.environ, "ORT_DISABLE_TELEMETRY": "1"}, **kw)
    if r.returncode != 0:
        raise BuildStop(f"{Path(str(cmd[0])).name} failed ({r.returncode}):\n{r.stdout[-3000:]}\n{r.stderr[-3000:]}")
    return r.stdout


def version_of_checkout() -> str:
    text = (REPO / "src" / "ytax_paperwork" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__ = "([^"]+)"', text).group(1)


def make_venv(out: Path, reuse: bool) -> Path:
    venv = out / "build-venv"
    python = venv / "Scripts" / "python.exe"
    if reuse and python.is_file():
        say(f"venv: reusing {venv}")
    else:
        if venv.exists():
            shutil.rmtree(venv)
        run([sys.executable, "-m", "venv", venv])
        run([python, "-m", "pip", "install", "--upgrade", "pip"])
    run([python, "-m", "pip", "install", "-c", CONSTRAINTS, PYINSTALLER, str(REPO)])
    return python


def build_programs(python: Path, out: Path, spec: Path = HERE / "ytax-paperwork.spec") -> Path:
    dist, work = out / "dist", out / "work"
    run([python, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", dist,
         "--workpath", work, spec], cwd=str(out))
    return dist / "ytax-paperwork"


# Run in the build venv: every package ytax-paperwork needs at run time, with its license files.
_RUNTIME = r'''
import json, re, sys
from importlib import metadata
from pathlib import Path
build_only = set(json.loads(sys.argv[1]))
pattern = re.compile(sys.argv[2], re.IGNORECASE)
def key(name): return re.sub(r"[-_.]+", "-", name).lower()
seen, todo, out = set(), ["ytax-paperwork"], []
while todo:
    name = key(todo.pop())
    if name in seen or name in build_only:
        continue
    seen.add(name)
    try:
        dist = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        continue
    for req in dist.requires or []:
        if "extra ==" in req:
            continue
        todo.append(re.split(r"[ ;<>=!~\[(]", req.strip(), 1)[0])
    files = [[str(f).replace("\\", "/"), str(dist.locate_file(f))] for f in dist.files or []
             if pattern.search(str(f).replace("\\", "/"))]
    meta = dist.metadata
    said = meta.get("License-Expression") or (meta.get("License") or "").strip().splitlines()[:1]
    said = said if isinstance(said, str) else " ".join(said)
    if not said or len(said) > 80:
        said = ", ".join(c.split(" :: ")[-1] for c in meta.get_all("Classifier") or []
                         if c.startswith("License ::")) or said[:80]
    out.append({"name": meta["Name"], "version": dist.version, "license": said, "files": files})
print(json.dumps(out))
'''


def licenses(python: Path, bundle: Path, kind: Kind | None = None) -> list:
    kind = kind or WINDOWS
    found = json.loads(run([python, "-c", _RUNTIME, json.dumps(sorted(BUILD_ONLY)), LICENSE_NAME.pattern]))
    root = bundle / "licenses"
    lines = []
    for dist in sorted(found, key=lambda d: d["name"].lower()):
        if dist["name"].lower() == "ytax-paperwork":
            continue
        folder = root / f"{dist['name']}-{dist['version']}"
        folder.mkdir(parents=True, exist_ok=True)
        for rel, f in dist["files"]:   # each in its place: two packages' LICENSE.txt never overwrite
            target = folder.joinpath(*[part for part in rel.split("/") if part not in ("", "..", ".")])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(f, target)
        added = SUPPLEMENTS.get(dist["name"].lower(), [])
        for f in added:
            shutil.copy(f, folder / ("AGPL-3.0.txt" if f.name == "LICENSE" else f.name))
        lines.append(f"{dist['name']} {dist['version']}: {dist['license'] or 'see licenses/'}"
                     + (" (additional license and notice files: " + ", ".join(
                         "AGPL-3.0.txt" if f.name == "LICENSE" else f.name for f in added) + ")" if added
                        else "" if dist["files"] else " (no license file in the package)"))
    for name, src in (("Python", kind.python_license()),):
        if src.is_file():
            (root / name).mkdir(parents=True, exist_ok=True)
            shutil.copy(src, root / name / src.name)
            lines.append(f"{name} {sys.version.split()[0]}: PSF-2.0 (the interpreter inside _internal)")
    pyi = json.loads(run([python, "-c", "import json, PyInstaller, pathlib; "
                          "p = pathlib.Path(PyInstaller.__file__).parent; "
                          "print(json.dumps([str(f) for f in p.parent.glob('pyinstaller-*.dist-info/**/*') "
                          "if f.is_file() and f.name.upper().startswith(('COPYING', 'LICENSE'))]))"]))
    if pyi:
        (root / "PyInstaller-bootloader").mkdir(parents=True, exist_ok=True)
        for f in pyi:
            shutil.copy(f, root / "PyInstaller-bootloader" / Path(f).name)
        lines.append(f"PyInstaller bootloader ({kind.launchers}): GPL-2.0-or-later with the bootloader exception")
    (bundle / "THIRD-PARTY-NOTICES.txt").write_text(
        f"ytax-paperwork includes these packages, each under its own license (texts in licenses{kind.slash}):\n\n"
        + "\n".join(lines) + "\n", encoding="utf-8")
    return lines


README = """ytax-paperwork {version}

Hides the names, addresses and identification numbers in your tax documents, and reads them into
Markdown text. Everything runs on this computer; nothing is sent anywhere.

  ytax-paperwork-gui.exe   double-click: opens the page in your browser, with no console window.
                      Click "Close ytax-paperwork" on the page when you are done.
  ytax-paperwork.exe       the command line (ytax-paperwork.exe --help); with no arguments, the page,
                      in a console window that stops it when closed.

pii-rules-sample.json  a sample rules file: every label and pattern ytax-paperwork knows by name,
                      and made-up strings. Copy it into a working folder as pii-rules.json,
                      edit it, and set configured to true; or choose the same rules on the page.

Keep this folder whole: both programs use the _internal folder beside them.
Read every redacted copy before you share it: this hides what its rules match, and cannot
promise that nothing else identifies you.

License: ytax-paperwork is licensed under the GNU Affero General Public License, version 3 only,
with the ytax Supplemental Terms: LICENSE, LICENSING.md and legal\\ in this folder.
PyMuPDF and MuPDF, inside it, are under the GNU Affero General Public License too; every other
package under its own license: THIRD-PARTY-NOTICES.txt and licenses\\.

Source: ytax-paperwork-{version}-source.zip is the source these programs were built from, offered
at no charge from the same place as this package, beside it (windows\\build.py in it builds them;
BUILD-ENVIRONMENT.txt names the Python and the packages used); also github.com/ytax-ai/ytax-paperwork.
The source of MuPDF, PyMuPDF, GEOS and the other copyleft parts is offered beside it too, each
named with its sha256 in SOURCES.md in this folder{but}; NATIVE-LIBRARIES.txt names every native file.
{pending}"""


def add_texts(manifest: dict, bundle: Path, kind: Kind) -> None:
    """The license texts the packages do not bring themselves, from windows/licenses, for what the
    manifest names as built into a component (`texts`), and a line for each such component in
    THIRD-PARTY-NOTICES.txt."""
    lines = []
    for c in manifest["components"]:
        for t in c.get("texts", []):
            if t.get("from"):
                into = bundle / "licenses" / t["at"]
                into.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(HERE / "licenses" / t["from"], into)
        if c.get("texts"):
            lines.append(f"Inside {c['name']}: " + "; ".join(
                f"{t['part']} (licenses{kind.slash}{t['at'].replace('/', kind.slash)})" for t in c["texts"]))
    with open(bundle / "THIRD-PARTY-NOTICES.txt", "a", encoding="utf-8") as f:
        f.write("\n" + "\n".join(lines) + "\n")


def check_texts(manifest: dict, bundle: Path) -> None:
    """Every part the manifest names as built into a component has its license text in the package: a
    file at the place named, with the words that show it is that part's. Stops otherwise."""
    lacking = []
    for c in manifest["components"]:
        for t in c.get("texts", []):
            at = bundle / "licenses" / t["at"]
            held = " ".join(at.read_text(encoding="utf-8", errors="replace").split()) if at.is_file() else ""
            if t["says"] not in held:
                lacking.append(f"{t['part']} in {c['name']} (licenses/{t['at']})")
    if lacking:
        raise BuildStop(f"no license text in the package for: {'; '.join(lacking)}")


def check_opencv_parts(manifest: dict, said: str) -> None:
    """Every library OpenCV says it was built with (`cv2.getBuildInformation()`) is one the manifest
    names a license text for (`cv2`). Stops otherwise."""
    [line] = re.findall(r"3rdparty dependencies:(.*)", said)
    named = {n for c in manifest["components"] for t in c.get("texts", []) for n in t.get("cv2", [])}
    unknown = sorted(set(line.split()) - named)
    if unknown:
        raise BuildStop(f"OpenCV has parts no license text is named for: {unknown}")


def readme(version: str, manifest: dict, allow_pending: set, text: str | None = None) -> str:
    """README.txt: a source released still pending (`--allow-pending`) named as not beside it."""
    text = text or README
    pending = [c for c in manifest["components"] if c.get("pending") and c["name"].lower() in allow_pending]
    if not pending:
        return text.format(version=version, but="", pending="")
    return text.format(version=version, but=", but for what is named below", pending=(
        "\nNot beside this package yet, as this release was built to be offered without it:\n"
        + "".join(f"  {c['name']} ({c['license']}), {c['in']}: {c['pending']}; from {c['upstream']}\n"
                  for c in pending)))


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if r.returncode:
        raise BuildStop(f"git {args[0]} failed: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def source_commit(repo: Path, given: str | None) -> str:
    """The commit the source in `repo` is, so VERSION.json names what the package is built from:
    a git checkout's HEAD with nothing changed or added that is not committed; or the commit
    `git archive` stamped in COMMIT (export-subst), as the source zip holds it too. `given`
    (--commit), if any, must be it: 7 of its hex characters or more. Stops otherwise."""
    if (repo / ".git").exists():
        commit = _git(repo, "rev-parse", "HEAD")
        if _git(repo, "status", "--porcelain"):
            raise BuildStop("the checkout has changes or files not committed: commit them, or build from a clean "
                            "checkout or a git archive of the commit")
    else:
        stamp = (repo / "COMMIT").read_text(encoding="utf-8").strip() if (repo / "COMMIT").is_file() else ""
        if not re.fullmatch(r"[0-9a-f]{40}", stamp):
            raise BuildStop("the source is neither a git checkout nor a git archive of a commit (COMMIT names "
                            "none): build from one of them")
        commit = stamp
    if given is not None and not re.fullmatch(r"[0-9A-Fa-f]{7,40}", given):
        raise BuildStop(f"--commit {given!r} names no commit: give 7 of its hex characters or more")
    if given is not None and not commit.startswith(given.lower()):
        raise BuildStop(f"--commit {given} is not the commit the source is ({commit})")
    return commit


def export_source(repo: Path, commit: str, into: Path) -> Path:
    """`git archive` of `commit` in the checkout `repo`, unpacked anew into `into`: what is built
    and what the source zip holds, never the working tree (nothing ignored, nothing not
    committed), its COMMIT stamped."""
    tree = into / f"ytax-paperwork-{commit[:12]}"
    if tree.exists():
        shutil.rmtree(tree)
    tree.mkdir(parents=True)
    tar = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", commit], capture_output=True)
    if tar.returncode:
        raise BuildStop(f"git archive failed: {tar.stderr.decode(errors='replace').strip()[:300]}")
    with tarfile.open(fileobj=io.BytesIO(tar.stdout)) as t:
        t.extractall(tree, filter="data")
    return tree


def _without_commit(argv: list) -> list:
    out, skip = [], False
    for a in argv:
        if skip:
            skip = False
        elif a == "--commit":
            skip = True
        elif not a.startswith("--commit="):
            out.append(a)
    return out


def source_zip(target: Path, version: str, commit: str, tree: Path | None = None) -> Path:
    """The source the programs are built from (`tree`, an export of the commit, `export_source`;
    this tree by default), with VERSION.json and COMMIT naming the commit: unpacked, it builds
    itself."""
    tree = tree or REPO
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{target.stem}/VERSION.json", json.dumps({"version": version, "commit": commit}, indent=2) + "\n")
        z.writestr(f"{target.stem}/COMMIT", commit + "\n")
        for name in SOURCE:
            top = tree / name
            for f in sorted([top] if top.is_file() else top.rglob("*")):
                # not what pip leaves in src (ytax_paperwork.egg-info) nor what Python compiles
                if f.is_file() and f.suffix != ".pyc" and not any(
                        part == "__pycache__" or part.endswith(".egg-info") for part in f.parts):
                    z.write(f, Path(target.stem) / f.relative_to(tree))
    return safe_zip(target)


def fold(programs: Path, out: Path, version: str, python: Path, commit: str | None,
         allow_pending: set = frozenset(), kind: Kind | None = None) -> Path:
    kind = kind or WINDOWS
    bundle = out / f"ytax-paperwork-{version}-{kind.name}"
    say(f"folder {bundle}")
    if bundle.exists():
        shutil.rmtree(bundle)
    shutil.copytree(programs, bundle, symlinks=True)
    (bundle / "README.txt").write_text(readme(version, load_manifest(kind.manifest), allow_pending, kind.readme),
                                       encoding="utf-8")
    shutil.copy(HERE.parent / "pii-rules-sample.json", bundle / "pii-rules-sample.json")
    (bundle / "VERSION.json").write_text(json.dumps({"version": version, "commit": commit}, indent=2) + "\n",
                                         encoding="utf-8")
    for name in LEGAL:
        (shutil.copytree if (REPO / name).is_dir() else shutil.copy)(REPO / name, bundle / name)
    licenses(python, bundle, kind)
    add_texts(load_manifest(kind.manifest), bundle, kind)
    shutil.copy(kind.sources, bundle / "SOURCES.md")
    shutil.copy(REPO / "CHANGELOG.md", bundle / "CHANGELOG.md")
    manifest = load_manifest(kind.manifest)
    check_versions(manifest, json.loads(run([python, "-c", _PROBE])))
    (bundle / "NATIVE-LIBRARIES.txt").write_text(native_inventory(manifest, bundle / "_internal", kind), encoding="utf-8")
    said = run([python, "-c", "import platform, sys; print(sys.version.split()[0], platform.platform())"]).split(" ", 1)
    (bundle / "BUILD-ENVIRONMENT.txt").write_text(
        f"Python {said[0]} on {said[1].strip()}; PyInstaller and these packages:\n\n"
        + run([python, "-m", "pip", "list", "--format=freeze"]), encoding="utf-8")
    return bundle


# Run in the build venv: a synthetic W-2 as a text PDF and as a photo of the same page.
_SAMPLE = r'''
import sys, pymupdf
from pathlib import Path
folder = Path(sys.argv[1])
doc = pymupdf.open(); page = doc.new_page(width=612, height=792)
for x, y, text in [(40, 60, "a Employee's social security number"), (40, 76, "900-11-2222"),
                   (40, 110, "e/f Employee's name, address, and ZIP code"), (40, 126, "Casey Example"),
                   (320, 60, "1 Wages, tips, other comp."), (320, 76, "51,200.00")]:
    page.insert_text((x, y), text, fontsize=11)
doc.save(folder / "originals" / "w2.pdf")
doc[0].get_pixmap(dpi=200).save(folder / "originals" / "w2-photo.png")
# a name with a soft hyphen in it, one split with a hyphen over two text blocks, one drawn with a
# ligature (a Helvetica whose byte 1 draws `ffi`)
(folder / "printed").mkdir()
doc = pymupdf.open(); page = doc.new_page(width=612, height=792)
font = doc.get_new_xref()
doc.update_object(font, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding << /Type /Encoding "
                        "/BaseEncoding /WinAnsiEncoding /Differences [ 1 /ffi ] >> >>")
doc.xref_set_key(page.xref, "Resources", f"<< /Font << /FX {font} 0 R >> >>")
lines = [(40, 100, "RECIPIENT'S name"), (40, 114, "Jor\\255dan Sample"), (40, 140, "Casey Exam-"),
         (40, 154, "ple"), (40, 180, "Riley Gri\\001n"), (320, 100, "1 Interest income"), (320, 114, "321.09")]
ops = "\n".join(f"BT /FX 9 Tf {x} {792 - y} Td ({t}) Tj ET" for x, y, t in lines)
contents = doc.get_new_xref(); doc.update_object(contents, "<<>>"); doc.update_stream(contents, ops.encode("latin-1"))
doc.xref_set_key(page.xref, "Contents", f"{contents} 0 R")
doc.save(folder / "printed" / "statement.pdf")
'''


def says_version(said: str, version: str) -> bool:
    """`ytax-paperwork --version`'s answer names this build's version exactly."""
    return said.strip() == f"ytax-paperwork {version}"


def check(bundle: Path, out: Path, python: Path, version: str, kind: Kind | None = None) -> None:
    kind = kind or WINDOWS
    exe = bundle / kind.exe
    manifest = load_manifest(kind.manifest)
    check_texts(manifest, bundle)
    check_opencv_parts(manifest, run([python, "-c", "import cv2; print(cv2.getBuildInformation())"]))
    said = run([exe, "--version"]).strip()
    if not says_version(said, version):
        raise BuildStop(f"{exe.name} --version said {said!r}, not ytax-paperwork {version}")
    folder = out / "check"
    if folder.exists():
        shutil.rmtree(folder)
    (folder / "originals").mkdir(parents=True)
    run([python, "-c", _SAMPLE, folder])
    # labels only: the name and the number are hidden for the captions they are printed under
    (folder / "pii-rules.json").write_text(json.dumps(
        {"configured": True, "labels": ["Name", "Social security number"]}), encoding="utf-8")
    made = json.loads(run([exe, "redact", "--folder", folder]).strip().splitlines()[-1])
    written = {f["original"]: f for f in made["files"] if f["status"] == "written"}
    if set(written) != {"w2.pdf", "w2-photo.png"}:
        raise BuildStop(f"the copies were not both written: {made}")
    both = json.loads(run([exe, "markdown", "--folder", folder, "--from", "both"]).strip().splitlines()[-1])
    md, mine = both["runs"]
    if len([f for f in mine["files"] if "md" in f]) != 2:
        raise BuildStop(f"the originals' Markdown was not both written: {mine}")
    for f in md["files"]:
        if "md" not in f:
            raise BuildStop(f"no Markdown for {f['file']}: {f.get('error')}")
        text = (folder / md["out"] / f["md"]).read_text(encoding="utf-8")
        if "51,200.00" not in text or "Casey" in text or "900-11-2222" in text:
            raise BuildStop(f"{f['md']}: the figure is missing or an identifier is left")
    # a folder whose name has letters no one Windows code page holds, its path printed to a pipe
    odd = folder / "transcribed Erkl\u00e4rung \u65e5\u672c"
    printed_path = run([exe, folder / "originals" / "w2.pdf", "--out", odd])
    if not (odd / "w2.md").is_file() or odd.name not in printed_path:
        raise BuildStop(f"a folder name in UTF-8 was not kept: {ascii(printed_path)}")
    say(f"check: {said}; 2 copies by label rules and their Markdown, the photo read by OCR; the originals' too")
    printed = out / "check-printed"
    if printed.exists():
        shutil.rmtree(printed)
    (printed / "originals").mkdir(parents=True)
    shutil.move(str(folder / "printed" / "statement.pdf"), str(printed / "originals" / "statement.pdf"))
    (printed / "pii-rules.json").write_text(json.dumps(
        {"configured": True, "literals": ["Jordan Sample", "Casey Example", "Riley Griffin"]}), encoding="utf-8")
    made = json.loads(run([exe, "redact", "--folder", printed]).strip().splitlines()[-1])
    [copy] = made["files"]
    if copy["status"] != "written" or copy.get("still_matching"):
        raise BuildStop(f"the printed names' copy: {copy}")
    said = run([python, "-c", "import sys, pymupdf; print(ascii(''.join(p.get_text() for p in pymupdf.open(sys.argv[1]))))",
                printed / "redacted" / copy["output"]])
    text = said.casefold()      # the copy's text as ascii(): a ligature left reads \\ufb03
    left = [piece for piece in ("jor", "sample", "casey", "exam", "ple", "riley", "gri", "\\ufb03") if piece in text]
    if left or "321.09" not in text:
        raise BuildStop(f"the printed names' copy still holds {left} or lost its figure")
    say("check: a soft hyphen, a split over two text blocks and a ligature: every piece of the names gone")
    source = out / kind.named_source(version)
    needed = [bundle / n for n in (*LEGAL, "THIRD-PARTY-NOTICES.txt", "BUILD-ENVIRONMENT.txt", "SOURCES.md",
                                   "NATIVE-LIBRARIES.txt", "CHANGELOG.md")]
    missing = [str(p.relative_to(bundle)) for p in needed if not p.exists()]
    if missing:
        raise BuildStop(f"not in the folder: {missing}")
    shipped = [bundle / n for n in ("README.txt", "pii-rules-sample.json", "VERSION.json", "BUILD-ENVIRONMENT.txt",
                                    "THIRD-PARTY-NOTICES.txt", "LICENSING.md", "SOURCES.md", "CHANGELOG.md")]
    shipped += [*(bundle / "legal").rglob("*"), *(bundle / "_internal" / "ytax_paperwork").rglob("*")]
    named = [str(p.relative_to(bundle)) for p in shipped if p.is_file() and NAMES.search(p.read_bytes())]
    with zipfile.ZipFile(source) as z:
        named += [f"{source.name}:{n}" for n in z.namelist() if NAMES.search(z.read(n))]
    if named:
        raise BuildStop(f"another program of the project is named in: {named}")


def zip_bundle(bundle: Path, into: Path) -> Path:
    target = into / f"{bundle.name}.zip"
    say(f"zip {target}")
    if target.exists():
        target.unlink()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(bundle.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(bundle.parent))
    return safe_zip(target)


def outside(name: str) -> bool:
    """A path that is absolute or climbs: an entry unpacked from it would land outside the folder
    it is unpacked into."""
    name = name.replace("\\", "/")
    return name.startswith("/") or re.match(r"^[A-Za-z]:", name) is not None or ".." in name.split("/")


def safe_zip(target: Path) -> Path:
    """Stops the build if any entry of the zip it wrote is absolute or holds "..": every zip the
    release carries unpacks inside its own folder."""
    with zipfile.ZipFile(target) as z:
        bad = [n for n in z.namelist() if outside(n)]
    if bad:
        raise BuildStop(f"{target.name} holds entries outside its folder: {bad[:5]}")
    return target


def load_manifest(path: Path = MANIFEST) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# Run in the build venv: the versions of what third-party-sources.json names, as shipped.
_PROBE = r'''
import json, platform, pymupdf, shapely, cv2, onnxruntime, pypdfium2.version as pv
from importlib import metadata
found = {"mupdf": pymupdf.VersionFitz, "pymupdf": pymupdf.VersionBind, "geos": shapely.geos_version_string,
         "pdfium": str(pv.PDFIUM_INFO.build), "opencv": cv2.__version__, "onnxruntime": onnxruntime.__version__,
         "python": platform.python_version()}
for name in ("certifi", "tqdm", "shapely", "numpy", "pillow"):
    found["dist:" + name] = metadata.version(name)
print(json.dumps(found))
'''


def check_versions(manifest: dict, found: dict) -> None:
    """Every component's version as third-party-sources.json names it, or stop."""
    wrong = [f"{c['name']}: {found.get(c['probe'])} shipped, {c['version']} named"
             for c in manifest["components"] if c.get("probe") and found.get(c["probe"]) != c["version"]]
    if wrong:
        raise BuildStop("the package ships other versions than third-party-sources.json names: " + "; ".join(wrong))


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def matches(rel: str, pattern: str) -> bool:
    """`rel` (a/b/c.dll) matches `pattern` a folder at a time: as many levels, each by fnmatch, so
    `numpy/_core/*` holds numpy/_core's own files and nothing in a folder below it."""
    parts, wants = rel.split("/"), pattern.split("/")
    return len(parts) == len(wants) and all(fnmatch.fnmatchcase(p, w) for p, w in zip(parts, wants))


def native_inventory(manifest: dict, internal: Path, kind: Kind | None = None) -> str:
    """NATIVE-LIBRARIES.txt: every native file under `internal` (.dll and .pyd on Windows), its component
    and its sha256; a link to one is the file it leads to. Stops on a file no component names, or one the
    manifest says is never shipped (FFmpeg)."""
    kind = kind or WINDOWS
    rows, unknown, never = [], [], []
    for f in sorted(p for p in internal.rglob("*") if not p.is_symlink() and kind.native(p)):
        rel = f.relative_to(internal).as_posix()
        if any(fnmatch.fnmatch(rel.lower(), pattern) for pattern in manifest.get("never", [])):
            never.append(rel)
            continue
        owner = next((c["name"] for c in manifest["components"]
                      if any(matches(rel, pattern) for pattern in c.get("files", []))), None)
        if owner is None:
            unknown.append(rel)
        rows.append(f"{_sha256(f)}  {rel}  ({owner})")
    if never or unknown:
        raise BuildStop(f"native files never to ship: {never}; native files no component in "
                        f"{kind.manifest.name} names: {unknown}")
    return (f"Every native library in _internal{kind.slash}, its component (SOURCES.md says where its source is) "
            "and its sha256:\n\n" + "\n".join(rows) + "\n")


def render_sources(manifest: dict, kind: Kind | None = None) -> str:
    """SOURCES.md, from third-party-sources.json."""
    kind = kind or WINDOWS
    shipped = [c for c in manifest["components"] if c.get("archive") or c.get("from_venv") or c.get("pending")]
    named = [c for c in manifest["components"] if c not in shipped]
    lines = ["<!--", "  Copyright (c) 2026 TRIPLE J AI LLC", "  SPDX-License-Identifier: AGPL-3.0-only",
             "  Contains original software from the ytax project.",
             "  See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.", "-->", "",
             f"# Where the source of each part of the {kind.title} is", "",
             f"Written by `python {kind.folder}/build.py --sources-md` from `{kind.folder}/{kind.manifest.name}`; "
             f"`{kind.folder}/build.py` checks that the package ships these versions and that every native file "
             "in it belongs to one of these parts (`NATIVE-LIBRARIES.txt` in the package names each, "
             "with its sha256).", "",
             f"ytax-paperwork's own source is `{kind.named_source('<version>')}`, beside the package, its commit "
             "in its `VERSION.json`; and <https://github.com/ytax-ai/ytax-paperwork>.", "",
             "## Offered beside the package", "",
             "Copyleft parts: their source is offered from the same place as the package, at no charge, "
             "for as long as the package is offered (AGPL-3.0 section 6(d); LGPL-2.1 section 4; MPL-2.0 "
             "section 3.2).", "",
             "| Part | Version | License | In the package | Source beside the package | sha256 |",
             "|---|---|---|---|---|---|"]
    for c in shipped:
        if c.get("pending"):
            where = f"**not yet beside the package**: {c['pending']} ({c['upstream']})"
            digest = "pinned when fetched"
        elif c.get("archive"):
            where = f"`{c['archive']}`, from {c['upstream']}"
            digest = f"`{c['sha256']}`" if c.get("sha256") else "pinned when fetched"
        else:
            where = f"`{c['from_venv']}-{c['version']}-source.zip`, its files as installed in the build ({c['upstream']})"
            digest = f"in {kind.sums_name} beside it"
        lines.append(f"| {c['name']} | {c['version']} | {c['license']} | {c['in']} | {where} | {digest} |")
    lines += ["", "## Named here", "",
              "Permissive parts: their exact source upstream.", "",
              "| Part | Version | License | In the package | Source |", "|---|---|---|---|---|"]
    for c in named:
        lines.append(f"| {c['name']} | {c['version'] or 'as built'} | {c['license']} | {c['in']} | {c['upstream']} |")
    lines += ["", "Never shipped: " + ", ".join(f"`{p}`" for p in manifest.get("never", [])) + ".", ""]
    return "\n".join(lines)


# Run in the build venv: the files a package installed (its own, as pip put them), as JSON pairs.
# Not what pip put beside site-packages (a console script's launcher, ../../Scripts/<name>.exe): it is
# no part of the package's source, and its path climbs out of the folder the zip unpacks into.
_FILES = r'''
import json, sys
from importlib import metadata
from pathlib import Path
dist = metadata.distribution(sys.argv[1])
print(json.dumps([[str(f).replace("\\", "/"), str(dist.locate_file(f))] for f in dist.files or []
                  if "__pycache__" not in str(f) and not str(f).endswith((".pyc", "RECORD", "INSTALLER", "REQUESTED"))
                  and ".." not in str(f).replace("\\", "/").split("/") and not Path(str(f)).is_absolute()]))
'''


def release(out: Path, version: str, commit: str, python: Path | None, sources: Path | None,
            manifest: dict, files_of=None, package: Path | None = None,
            allow_pending: set = frozenset(), kind: Kind | None = None) -> tuple[Path, list[str]]:
    """<out>\\release\\, made anew: the source zip, each copyleft component's source (an archive
    from `sources`, checked by its sha256, or a zip of its installed files), SOURCES.md,
    SHA256SUMS.txt; and `package`, the package zip, only once nothing is lacking. A component
    whose source is `pending` lacks it, unless `allow_pending` names it (lower case): then it is
    recorded in ALLOWED-PENDING.txt. Returns the folder and what it lacks."""
    kind = kind or WINDOWS
    folder = out / "release"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    source_zip(folder / kind.named_source(version), version, commit)
    shutil.copy(kind.sources, folder / kind.sources_name)
    lacking = []
    if files_of is None:
        def files_of(name):
            return json.loads(run([python, "-c", _FILES, name]))
    allowed = []
    for c in manifest["components"]:
        if c.get("pending"):
            if c["name"].lower() in allow_pending:
                allowed.append(f"{c['name']} ({c['license']}): {c['pending']}")
            else:
                lacking.append(f"{c['name']} ({c['license']}): {c['pending']}; from {c['upstream']}")
        elif c.get("from_venv"):
            target = folder / f"{c['from_venv']}-{c['version']}-source.zip"
            # the same bytes from every build: the packages for Windows and for Linux are offered on one
            # page, where one file name has one checksum. So no file date, system or compression in it.
            with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as z:
                for rel, f in sorted(files_of(c["from_venv"])):
                    if not outside(rel):            # inside site-packages only
                        entry = zipfile.ZipInfo(f"{target.stem}/{rel}", (1980, 1, 1, 0, 0, 0))
                        entry.create_system, entry.external_attr = 3, 0o100644 << 16
                        z.writestr(entry, Path(f).read_bytes())
        elif c.get("archive"):
            found = sources / c["archive"] if sources else None
            if found is None or not found.is_file():
                lacking.append(f"{c['archive']} ({c['name']} {c['version']}, {c['license']}): from {c['upstream']}")
            elif not c.get("sha256"):
                lacking.append(f"{c['archive']}: its sha256 {_sha256(found)} is not pinned in third-party-sources.json "
                               "yet; check it against upstream's, then pin it")
            elif _sha256(found) != c["sha256"]:
                raise BuildStop(f"{found}: sha256 {_sha256(found)}, third-party-sources.json pins {c['sha256']}")
            else:
                shutil.copy(found, folder / c["archive"])
    if allowed:
        (folder / "ALLOWED-PENDING.txt").write_text(
            "Released with these sources not yet beside the package, as the build was told to "
            "(--allow-pending):\n\n" + "\n".join(allowed) + "\n", encoding="utf-8")
    if lacking:
        (folder / "MISSING-SOURCES.txt").write_text(
            "This release is not complete: these sources must be beside the package before it is offered.\n\n"
            + "\n".join(lacking) + "\n", encoding="utf-8")
    elif package is not None:
        shutil.copy(package, folder / package.name)       # the package last, once every source is here
    for f in sorted(folder.glob("*.zip")):                 # the package too, when it is here
        safe_zip(f)
    sums = [f"{_sha256(f)}  {f.name}" for f in sorted(folder.iterdir())
            if f.is_file() and f.name not in (kind.sums_name, "MISSING-SOURCES.txt")]
    (folder / kind.sums_name).write_text("\n".join(sums) + "\n", encoding="utf-8")
    return folder, lacking


WINDOWS = Kind(
    name="windows-x64", exe="ytax-paperwork.exe", launchers="the two .exe files", slash="\\",
    title="Windows package", folder="windows", manifest=MANIFEST, spec=HERE / "ytax-paperwork.spec",
    sources=REPO / "SOURCES.md", readme=README, python_license=lambda: Path(sys.base_prefix) / "LICENSE.txt",
    native=lambda p: p.suffix.lower() in (".dll", ".pyd"),
    source_zip="ytax-paperwork-{version}-source.zip", sources_name="SOURCES.md", sums_name="SHA256SUMS.txt")


def make(programs: Path, out: Path, version: str, commit: str, python: Path, sources: Path | None,
         allow: set, kind: Kind, pack: Callable[[Path, Path], Path], more: Callable[[Path], None] = lambda b: None) -> int:
    """The folder from `programs` (with what `more` adds to it), checked, packed by `pack`, and the
    release folder: main's exit code."""
    bundle = fold(programs, out, version, python, commit, allow, kind)
    more(bundle)
    source = source_zip(out / kind.named_source(version), version, commit)
    check(bundle, out, python, version, kind)
    source.unlink()
    target = pack(bundle, out)
    folder, lacking = release(out, version, commit, python, sources, load_manifest(kind.manifest), package=target,
                              allow_pending=allow, kind=kind)
    size = sum(f.stat().st_size for f in bundle.rglob("*") if f.is_file() and not f.is_symlink()) >> 20
    total = sum(f.stat().st_size for f in folder.iterdir() if f.is_file()) >> 20
    say(f"done: {bundle} ({size} MB); {target} ({target.stat().st_size >> 20} MB); release {folder} ({total} MB)")
    if lacking:
        print(f"[build] INCOMPLETE: the package is built and checked ({target}); the release lacks these, "
              "so the package is not put in it:\n  " + "\n  ".join(lacking), file=sys.stderr)
        return INCOMPLETE
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, help="where everything this run writes goes")
    ap.add_argument("--version", default=None, help="default: the checkout's own")
    ap.add_argument("--reuse-venv", action="store_true", help="keep <out>\\build-venv from an earlier run")
    ap.add_argument("--commit", default=None, help="the commit the source must be (a checkout's HEAD, or the "
                    "commit a git archive stamped in COMMIT)")
    ap.add_argument("--allow-pending", action="append", default=[], metavar="NAME",
                    help="release with this component's source still pending (third-party-sources.json), "
                    "recorded in ALLOWED-PENDING.txt")
    ap.add_argument("--sources", type=Path, default=None,
                    help="the folder holding the third-party source archives third-party-sources.json names")
    ap.add_argument("--sources-md", action="store_true", help="write SOURCES.md from third-party-sources.json and stop")
    args = ap.parse_args(argv)
    if args.sources_md:
        (REPO / "SOURCES.md").write_text(render_sources(load_manifest()), encoding="utf-8")
        say(f"wrote {REPO / 'SOURCES.md'}")
        return 0
    if sys.platform != "win32":
        print("[build] STOPPED: run this on Windows", file=sys.stderr)
        return 2
    if args.out is None:
        ap.error("--out is required")
    out = args.out.resolve()
    try:
        commit = source_commit(REPO, args.commit)
        if (REPO / ".git").exists():
            # a checkout: its commit exported, and that export's own build.py run on it
            tree = export_source(REPO, commit, out / "source")
            say(f"source: {tree} (git archive {commit})")
            return subprocess.call([sys.executable, str(tree / "windows" / "build.py"),
                                    *_without_commit(sys.argv[1:] if argv is None else argv), "--commit", commit])
    except BuildStop as stop:
        print(f"[build] STOPPED: {stop}", file=sys.stderr)
        return 2
    version = args.version or version_of_checkout()
    if render_sources(load_manifest()) != (REPO / "SOURCES.md").read_text(encoding="utf-8"):
        print("[build] STOPPED: SOURCES.md is not third-party-sources.json's: run build.py --sources-md",
              file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    allow = {x.lower() for x in args.allow_pending}
    try:
        python = make_venv(out, args.reuse_venv)
        programs = build_programs(python, out)
        return make(programs, out, version, commit, python, args.sources, allow, WINDOWS, zip_bundle)
    except BuildStop as stop:
        print(f"[build] STOPPED: {stop}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
