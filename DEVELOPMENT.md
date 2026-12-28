<!--
  Copyright (c) 2026 TRIPLE J AI LLC
  SPDX-License-Identifier: AGPL-3.0-only
  Contains original software from the ytax project.
  See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
-->

# Developing ytax-paperwork

```
python3 -m venv .venv
.venv/bin/python -m pip install -e . pytest
.venv/bin/python -m pytest
```

`omegaconf` 2.4 needs no `antlr4`, so every dependency installs from a wheel. Synthetic documents
only, everywhere in this repository.

## The Windows package

`windows/build.py`, run on Windows with Python 3.13.16, whose built-in parts' license texts
`windows/licenses/Python` holds (another version stops the build), builds the package on its own: a fresh
build venv, ytax-paperwork and every dependency at the version `windows/constraints.txt` pins,
PyInstaller, and one folder holding `ytax-paperwork.exe` (console) and `ytax-paperwork-gui.exe` (no
console window) over one shared `_internal\`. Beside them: ytax-paperwork's own `LICENSE`,
`LICENSING.md` and `legal\`; every dependency's license texts in `licenses\`, each in its place in
the package (a package that ships none gets one from `windows\licenses\`); `BUILD-ENVIRONMENT.txt`;
`SOURCES.md`; `NATIVE-LIBRARIES.txt` (every `.dll` and `.pyd`, its component and its sha256); the
`CHANGELOG.md`; and the commit in `VERSION.json`: the source must be a clean git checkout or a
`git archive` of a commit (whose `COMMIT` file names it; the source zip unpacked is one), and
`--commit`, if given, must be that commit, 7 of its hex characters or more; anything else stops.
From a checkout it exports the commit into `<out>\source\` with `git archive` and runs that
export's own `windows\build.py`, so nothing ignored or not committed is built or zipped. It checks that the package ships the versions
`windows/third-party-sources.json` names and that every native file belongs to one of its
components (never FFmpeg), runs the built programs on synthetic PDFs (a name printed with a soft
hyphen, split over two text blocks and drawn with a ligature among them), checks that those files
are there and that nothing shipped names another program, and zips the folder.

The source is not inside the package. `<out>\release\` holds what a release offers from one place,
at no charge, for as long as the package is offered (AGPL-3.0 section 6(d), LGPL-2.1 section 4,
MPL-2.0 section 3.2):

- `ytax-paperwork-<version>-source.zip`: what builds the programs (`src`, `windows`, `pyproject.toml`,
  the README, the changelog, `SOURCES.md`, the sample rules, the license documents), its commit in
  its `VERSION.json` and `COMMIT`: unpacked, `windows\build.py` in it builds it;
- the source of each copyleft component `windows/third-party-sources.json` names: an archive from
  `--sources DIR`, checked by its pinned sha256 (MuPDF, PyMuPDF, GEOS), or a zip of the package's
  own installed files from the build venv (certifi, tqdm);
- `SOURCES.md` (rendered from the same JSON by `python windows/build.py --sources-md`; the build
  stops when the two differ) and `SHA256SUMS.txt`;
- last, the package zip, `ytax-paperwork-<version>-windows-x64.zip`, put there only when every source
  is.

`release\` is made anew each run. A source `--sources` does not hold, one whose sha256 is not
pinned yet, or one still pending (Eigen, compiled into ONNX Runtime) is named in
`release\MISSING-SOURCES.txt`, the package zip stays in `<out>`, and the run ends with exit code
3: the package is built and checked, the release is not complete. `--allow-pending NAME` releases
with that pending source named in `release\ALLOWED-PENDING.txt` and in the package's own
`README.txt` instead. Exit 0 means complete.
See the script's docstring.

### License texts of built-in parts

`texts` in `windows/third-party-sources.json` and `linux/third-party-sources.json` names what is compiled
into Python and OpenCV, and where in the package its license text is. A text no package brings is in
`windows/licenses/Python` or `windows/licenses/OpenCV`, copied from the source of the version shipped. The
build stops when a named part has no text, or when OpenCV reports a library that is not named; the Linux
build also checks the texts against the sources it builds from. When Python or OpenCV changes, take the
texts again: Python's `Doc/license.rst`, `Modules/expat/COPYING` and `Misc/sbom.spdx.json` (and
`Misc/externals.spdx.json` for Windows, whose mpdecimal is another version).

## Windows acceptance tests

Run this on Windows after the build. Use a Python environment with Playwright and Microsoft Edge
installed on the machine. Pass the build venv's Python separately so the runner can create and inspect
synthetic PDFs with PyMuPDF.

```powershell
python scripts/windows_uat.py <package.zip> <build-venv-python.exe> <new-results-directory>
```

The runner extracts the ZIP, tests the CLI and GUI launchers, redacts synthetic PDFs and photos,
checks the Markdown, and drives the browser workflow in headless Edge. It writes
`windows-uat-results.json` with the ZIP's SHA-256 and each case result.

### Verify GEOS replacement on Windows

Use the GEOS version and source archive named in `SOURCES.md`. Build an
interface-compatible Windows x64 GEOS DLL pair separately. Preserve the DLL
names and the C interface DLL's dependency on the GEOS implementation DLL as
shipped in `_internal\Shapely.libs`. Place both replacement DLLs in a directory
under those shipped filenames and add `--geos-dll-dir <directory>` to the
acceptance command.

The runner requires both replacement hashes to differ from the bundled files,
installs them in a separate extracted copy, and repeats CLI redaction and OCR
on the synthetic PDF and photo. It records both sets of DLL hashes and the test
result alongside the package SHA-256.

## The Linux package

`linux/build.py`, run on Linux with podman and a Python 3.12 or later, builds the package with
`windows/build.py`'s own steps and checks, inside a container `linux/Containerfile` makes: Debian 11,
named by its digest, with the Python the Windows package has, built from its pinned source:

```
python3 linux/build.py --out DIR --sources DIR
```

`--sources` holds the same archives as for Windows. `DIR/build/release/` then holds the
`ytax-paperwork-<version>-linux-x64.tar.gz`, its source zip, the third-party sources,
`SOURCES-linux-x64.md` and `SHA256SUMS-linux-x64.txt`: names of their own, so both packages can be offered
from one place. Exit codes are those of `windows/build.py`. What differs, and why, is in the script's
docstring: OpenCV is built from its source distribution without FFmpeg, Qt and OpenBLAS (the first run
takes about ten minutes; `--reuse` keeps the result), and the build stops when a file needs a library
that is neither in the package nor on every Linux system, or a newer GNU C library than 2.31.
`linux/third-party-sources.json` names the native parts, `linux/SOURCES.md` is rendered from it
(`--sources-md`). The package's GEOS is two shared libraries in `_internal/shapely.libs`: a rebuilt pair
under the same names replaces them.

Acceptance, with a Python that has Playwright and its Chromium, and another that has PyMuPDF:

```
python scripts/linux_uat.py PACKAGE.tar.gz FIXTURE_PYTHON NEW_RESULTS_DIR \
    --image docker.io/library/ubuntu:24.04 --image docker.io/library/fedora:latest --trace-image IMAGE
```

It runs the Windows acceptance cases on this computer and in each clean image with no network, and,
under `strace` in `--trace-image`, records every address the programs name in a whole run, OCR
included, with a network there. It asks for the page's right address as another user too: on this
computer from a container of the first `--image` on this computer's network, and in each image between
two ordinary users and root. With `--geos-dir`, a folder with another build of the two GEOS libraries
under their names in the package, it also puts them in place of the package's and runs the programs on
them. It writes `linux-uat-results.json`.

## Before a release

```
python scripts/release_check.py --ref <tag>
```

checks the tree `git archive` makes of the tag (`.gitattributes` leaves the development-only files
out): no development-record wording, no script importing another program, no identifier's shape
but a made-up one, no document file, and the license notice on every original file. How the public
repository is made from that tree: `docs/PUBLIC-SNAPSHOT.md`.

The Python package's own metadata says `AGPL-3.0-only`, and its sdist and wheel carry `LICENSE`,
`LICENSING.md` and `legal/` (`tests/test_release.py` builds both and looks).
