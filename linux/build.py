# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Build ytax-paperwork's Linux x64 package, on Linux with podman and any Python 3.12 or later:

    python3 linux/build.py --out DIR [--sources DIR] [--commit SHA] [--allow-pending NAME] [--reuse]
    python3 linux/build.py --sources-md          # linux/SOURCES.md from linux/third-party-sources.json

The build runs inside a container, made by linux/Containerfile: Debian 11, named by its digest, and the
Python the Windows package has, built there from python.org's source as a shared library. So the
programs run on a system with GNU C library GLIBC or later. The steps, the
checks and the release folder are windows/build.py's own (its docstring says each); what is written
here is what differs:

- OpenCV is built from its source distribution, at the version windows/constraints.txt pins, without
  what ytax-paperwork never uses: its ready-made Linux wheel needs FFmpeg, Qt, OpenBLAS and GCC's
  Fortran and quad-math libraries to load at all. Every other package is the ready-made wheel.
- Every library a file of the package needs is in the package or one of SYSTEM's, the ones every
  Linux system of that age has, and no file needs a newer GNU C library than GLIBC; else it stops.
- The libraries taken from the build's Debian are at the version third-party-sources.json names,
  with their license text (licenses/Debian-<package>).
- The license texts in windows/licenses are checked against the very sources they were taken from:
  Python's, whose own list of what it holds (Misc/sbom.spdx.json) must be the manifest's, and OpenCV's.
- The package is a .tar.gz, which keeps the programs' executable bit. The source zip, SOURCES and
  SHA256SUMS have names of their own, so that they can stand beside the Windows package's.

Everything a run writes is under --out: `source/` (the commit, exported) and `build/`, the release
in `build/release/`. Exit 0: complete; 3: built and checked, but a source is lacking; 2: stopped.
Nothing is published.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("ytax_paperwork_windows_build", HERE.parent / "windows" / "build.py")
win = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(win)
BuildStop, say, run = win.BuildStop, win.say, win.run

PYTHON = "3.13.16"                  # the Windows package's; linux/Containerfile builds it from its source
IMAGE = f"localhost/ytax-paperwork-build:{PYTHON}"
PYTHON_SOURCE = Path("/usr/src/python")          # in the image, as unpacked
GLIBC = "2.31"                      # the oldest GNU C library the package runs with
# the newest versions its files may ask for: the C library's, and those of the GCC 10 of that age
LIMITS = {"GLIBC": GLIBC, "GLIBCXX": "3.4.28", "CXXABI": "1.3.12", "GCC": "7.0.0"}
# what a file of the package may need from the system: the GNU C library's own, and GCC's runtime
SYSTEM = {"libc.so.6", "libm.so.6", "libdl.so.2", "libpthread.so.0", "librt.so.1", "libutil.so.1",
          "ld-linux-x86-64.so.2", "libstdc++.so.6", "libgcc_s.so.1"}
OPENCV_OFF = ["FFMPEG", "GSTREAMER", "V4L", "1394", "QT", "GTK", "IPP", "LAPACK", "OPENCL", "VA", "AVIF", "JASPER",
              "OPENEXR", "OBSENSOR", "EIGEN", "ITT"]
OPENCV_OWN = ["ZLIB", "JPEG", "PNG", "TIFF", "WEBP", "OPENJPEG"]     # its own copy, never the system's
OPENCV_PARTS = ["protobuf", "flatbuffers", "libjpeg-turbo", "libwebp", "libpng", "libtiff", "openjpeg", "zlib",
                "harfbuzz", "mlas", "dlpack"]
# a license text in OpenCV's source: a third-party library's, a module's own part's, the built-in font's
OPENCV_LICENSE = re.compile(r"[^/]+/opencv/(?:3rdparty/(?P<third>[\w-]+)|modules/\w+/3rdparty/(?P<own>[\w-]+)"
                            r"|modules/imgproc/(?P<fonts>fonts))/"
                            r"(?P<file>(?i:[^/]*licen[cs]e|copying|readme\.ijg|copyright|[^/]*_ofl)[^/]*)")

README = """ytax-paperwork {version} for Linux (x64)

Hides the names, addresses and identification numbers in your tax documents, and reads them into
Markdown text. Everything runs on this computer; nothing is sent anywhere.

Unpack it, and in a terminal, in this folder:

  ./ytax-paperwork-gui     opens the page in your browser. Click "Close ytax-paperwork" on the page
                           when you are done.
  ./ytax-paperwork         the command line (./ytax-paperwork --help); with no arguments, the page,
                           until you press Ctrl+C.

On the page, type your working folder's full path (such as /home/you/taxes): choosing it in a
window is for Windows only. If no browser opens, open the address the program prints.

It needs a 64-bit Intel or AMD computer and a Linux with the GNU C library {glibc} or later (such as
Debian 11, Ubuntu 20.04, Fedora 32 or later), with the C++ library those systems come with
(libstdc++). Nothing is installed: to remove it, delete this folder.

pii-rules-sample.json  a sample rules file: every label and pattern ytax-paperwork knows by name,
                       and made-up strings. Copy it into a working folder as pii-rules.json,
                       edit it, and set configured to true; or choose the same rules on the page.

Keep this folder whole: both programs use the _internal folder beside them.
Read every redacted copy before you share it: this hides what its rules match, and cannot
promise that nothing else identifies you.

License: ytax-paperwork is licensed under the GNU Affero General Public License, version 3 only,
with the ytax Supplemental Terms: LICENSE, LICENSING.md and legal/ in this folder.
PyMuPDF and MuPDF, inside it, are under the GNU Affero General Public License too; every other
package under its own license: THIRD-PARTY-NOTICES.txt and licenses/.

Source: ytax-paperwork-{version}-linux-x64-source.zip is the source these programs were built from,
offered at no charge from the same place as this package, beside it (linux/build.py in it builds
them; BUILD-ENVIRONMENT.txt names the system, the Python and the packages used); also
github.com/ytax-ai/ytax-paperwork.
The source of MuPDF, PyMuPDF, GEOS and the other copyleft parts is offered beside it too, each
named with its sha256 in SOURCES.md in this folder{but}; NATIVE-LIBRARIES.txt names every native file.
{pending}""".replace("{glibc}", GLIBC)


def is_elf(path: Path) -> bool:
    if not path.is_file():
        return False
    with open(path, "rb") as f:
        return f.read(4) == b"\x7fELF"


LINUX = win.Kind(
    name="linux-x64", exe="ytax-paperwork", launchers="ytax-paperwork and ytax-paperwork-gui", slash="/",
    title="Linux package", folder="linux", manifest=HERE / "third-party-sources.json", spec=win.WINDOWS.spec,
    sources=HERE / "SOURCES.md", readme=README,
    python_license=lambda: Path(os.__file__).parent / "LICENSE.txt", native=is_elf,
    source_zip="ytax-paperwork-{version}-linux-x64-source.zip", sources_name="SOURCES-linux-x64.md",
    sums_name="SHA256SUMS-linux-x64.txt")


# --- what the package needs from the system --------------------------------------------------------

def newest(text: str, name: str = "GLIBC") -> tuple:
    """The newest `name`_x.y that readelf's version needs in `text` ask for, as numbers."""
    return max((tuple(int(n) for n in v.split(".")) for v in re.findall(rf"\b{name}_(\d+(?:\.\d+)+)", text)),
               default=())


def _readelf(path: Path) -> str:
    return subprocess.run(["readelf", "-W", "-d", "-V", str(path)], capture_output=True, text=True, check=True).stdout


def needs(bundle: Path) -> str:
    """What every native file of `bundle` needs from the system, for NATIVE-LIBRARIES.txt. Stops on a
    library that is neither in the package nor SYSTEM's, and on a version newer than LIMITS."""
    files = sorted(p for p in bundle.rglob("*") if not p.is_symlink() and is_elf(p))
    held = {p.name for p in bundle.rglob("*")}
    lacking, asked = [], dict.fromkeys(LIMITS, ())
    from_system = set()
    for f in files:
        said = _readelf(f)
        wanted = set(re.findall(r"\(NEEDED\).*\[(.+?)\]", said))
        lacking += [f"{f.relative_to(bundle)} needs {n}" for n in sorted(wanted - held - SYSTEM)]
        from_system |= wanted & SYSTEM - held
        # what a library defines is listed as what it needs is: only the needs count
        need = said.split("Version needs section", 1)[1] if "Version needs section" in said else ""
        for name, limit in LIMITS.items():
            want = newest(need, name)
            asked[name] = max(asked[name], want)
            if want > tuple(int(n) for n in limit.split(".")):
                lacking.append(f"{f.relative_to(bundle)} needs {name}_{'.'.join(map(str, want))}")
    if lacking:
        raise BuildStop(f"not on every system with the GNU C library {GLIBC}: " + "; ".join(lacking))
    return ("\nUsed from the system, not in the package: " + ", ".join(sorted(from_system)) + "\nThe newest version "
            "of each that a file here asks for: "
            + ", ".join(f"{name}_{'.'.join(map(str, v))}" for name, v in asked.items() if v) + "\n")


# --- what the package adds to windows/build.py's folder --------------------------------------------

def debian(manifest: dict, bundle: Path) -> list[str]:
    """The license text of each library taken from the build's Debian, whose version there must be the
    manifest's: the lines THIRD-PARTY-NOTICES.txt gains."""
    lines = []
    for c in manifest["components"]:
        if not c.get("debian"):
            continue
        version = run(["dpkg-query", "-W", "-f=${Version}", c["debian"]]).strip()
        if version != c["version"]:
            raise BuildStop(f"{c['debian']} is {version} here, {c['version']} in {LINUX.manifest.name}")
        into = bundle / "licenses" / f"Debian-{c['debian']}-{version.split(':')[-1]}"
        into.mkdir(parents=True)
        shutil.copy(Path("/usr/share/doc") / c["debian"] / "copyright", into / "copyright")
        lines.append(f"{c['name']} {version}: {c['license']} (from Debian 11, package {c['debian']})")
    return lines


def opencv_licenses(sdist: Path, bundle: Path, version: str) -> None:
    """The license texts of what this build compiled into OpenCV, and a note that the general list
    beside them, which OpenCV's packages all carry, names parts that are not here."""
    [folder] = (bundle / "licenses").glob(f"opencv[-_]python-{version}")
    found = set()
    with tarfile.open(sdist) as t:
        for m in t.getmembers():
            found_in = OPENCV_LICENSE.fullmatch(m.name)
            if not m.isfile() or not found_in or found_in["third"] not in (None, *OPENCV_PARTS):
                continue
            name = found_in["third"] or found_in["own"] or found_in["fonts"]
            into = folder / "built-in" / name / found_in["file"]
            into.parent.mkdir(parents=True, exist_ok=True)
            into.write_bytes(t.extractfile(m).read())
            found.add(name)
    lacking = {*OPENCV_PARTS, "fonts"} - found
    if lacking:
        raise BuildStop(f"no license text for {sorted(lacking)} in {sdist.name}")
    (folder / "BUILT-WITHOUT.txt").write_text(
        "OpenCV in this package was built from its source distribution, without FFmpeg, Qt, libvpx, OpenBLAS, "
        "OpenSSL, libaom,\nlibavif, dav1d, Intel IPP or CLAPACK, which cv2/LICENSE-3RD-PARTY.txt names for OpenCV's "
        "ready-made packages. What is\ninside it is named, with its license text, in THIRD-PARTY-NOTICES.txt.\n", encoding="utf-8")


def _words(text: str) -> str:
    """`text` without what a comment or a heading is drawn with: its words alone."""
    return " ".join(re.sub(r"(?m)^\s*(/\*+|\*+/|\*)|\*/", " ", text).split())


def texts_are_the_sources(manifest: dict, sdist: Path, python: Path = PYTHON_SOURCE) -> None:
    """Every license text windows/licenses holds of Python's or OpenCV's parts stands, word for word, in
    the source this package was built from (`source`), and every part Python's own list names is the
    manifest's, at its version. Stops otherwise."""
    wrong, named = [], {}
    with tarfile.open(sdist) as t:
        top = t.next().name.split("/")[0]
        for c in manifest["components"]:
            for part in c.get("texts", []):
                named.update([part["sbom"].split()] if part.get("sbom") else [])
                if not part.get("source"):
                    continue
                if c["name"] == "OpenCV":
                    held = t.extractfile(f"{top}/opencv/{part['source']}").read()
                else:
                    held = (python / part["source"]).read_bytes()
                ours = (win.HERE / "licenses" / part["from"]).read_text(encoding="utf-8")
                if _words(ours) not in _words(held.decode("utf-8", errors="replace")):
                    wrong.append(f"{part['from']} is not {part['source']}'s")
    listed = {p["name"]: p["versionInfo"]
              for p in json.loads((python / "Misc" / "sbom.spdx.json").read_text(encoding="utf-8"))["packages"]}
    listed.pop("macholib", None)                 # for a Mac only, and left out of the package
    if listed != named:
        wrong.append(f"Python's own list names {listed}, {LINUX.manifest.name} {named}")
    if wrong:
        raise BuildStop("; ".join(wrong))


def tar_bundle(bundle: Path, into: Path) -> Path:
    target = into / f"{bundle.name}.tar.gz"
    say(f"tar {target}")

    def plain(m: tarfile.TarInfo) -> tarfile.TarInfo:
        m.uid = m.gid = 0
        m.uname = m.gname = ""
        m.mode = 0o755 if m.isdir() or m.mode & 0o100 else 0o644
        return m
    with tarfile.open(target, "w:gz") as t:
        t.add(bundle, bundle.name, filter=plain)
    return safe_tar(target)


def safe_tar(target: Path) -> Path:
    """Stops the build if the archive holds an entry that would land, or a link that leads, outside its
    one folder, or anything but files, folders and links."""
    top = target.name.removesuffix(".tar.gz")
    bad = []
    with tarfile.open(target) as t:
        for m in t.getmembers():
            to = os.path.normpath(os.path.join(os.path.dirname(m.name), m.linkname)) if m.issym() else m.name
            if (win.outside(m.name) or m.name.split("/")[0] != top or not (m.isfile() or m.isdir() or m.issym())
                    or to.split("/")[0] != top or m.linkname.startswith("/")):
                bad.append(m.name)
    if bad:
        raise BuildStop(f"{target.name} holds entries outside its folder: {bad[:5]}")
    return target


# --- the build, inside the container ----------------------------------------------------------------

def opencv(python: Path, out: Path, manifest: dict, reuse: bool) -> tuple[Path, Path]:
    """OpenCV's source distribution, its sha256 checked by pip, and the wheel built from it."""
    [c] = [c for c in manifest["components"] if c["name"] == "OpenCV"]
    wheels = out / "wheels"
    asked = out / "opencv.txt"
    asked.write_text(f"{c['sdist']} --hash=sha256:{c['sdist_sha256']}\n", encoding="utf-8")
    sdist = wheels / f"{c['sdist'].replace('-', '_').replace('==', '-')}.tar.gz"
    built = sorted(wheels.glob("opencv_python-*.whl"))
    if not (reuse and built and sdist.is_file()):
        for old in built:
            old.unlink()
        env = {"PIP_BUILD_CONSTRAINT": str(HERE / "build-constraints.txt"),
               "CMAKE_BUILD_PARALLEL_LEVEL": os.environ.get("JOBS", "8"),
               "CMAKE_ARGS": " ".join([*(f"-DWITH_{x}=OFF" for x in OPENCV_OFF), "-DBUILD_ITT=OFF",
                                       *(f"-DBUILD_{x}=ON" for x in OPENCV_OWN)])}
        os.environ.update(env)
        from_source = ["--no-deps", "--no-binary", "opencv-python", "--require-hashes", "-r", asked]
        run([python, "-m", "pip", "download", "-d", wheels, *from_source])
        run([python, "-m", "pip", "wheel", "-w", wheels, *from_source])
        built = sorted(wheels.glob("opencv_python-*.whl"))
    [wheel] = built
    return sdist, wheel


def inside(args, out: Path, commit: str, version: str) -> int:
    manifest = win.load_manifest(LINUX.manifest)
    venv = out / "build-venv"
    python = venv / "bin" / "python"
    if venv.exists():
        shutil.rmtree(venv)
    run([sys.executable, "-m", "venv", venv])
    run([python, "-m", "pip", "install", "--upgrade", "pip"])
    sdist, wheel = opencv(python, out, manifest, args.reuse)
    texts_are_the_sources(manifest, sdist)
    run([python, "-m", "pip", "install", "-c", win.CONSTRAINTS, win.PYINSTALLER, wheel, str(win.REPO)])
    said = run([python, "-c", "import cv2; print(cv2.getBuildInformation())"])
    programs = win.build_programs(python, out, LINUX.spec)

    def more(bundle: Path) -> None:
        with open(bundle / "THIRD-PARTY-NOTICES.txt", "a", encoding="utf-8") as f:
            f.write("\n".join(debian(manifest, bundle)) + "\n")
        opencv_licenses(sdist, bundle, manifest_version(manifest))
        with open(bundle / "NATIVE-LIBRARIES.txt", "a", encoding="utf-8") as f:
            f.write(needs(bundle))
        with open(bundle / "BUILD-ENVIRONMENT.txt", "a", encoding="utf-8") as f:
            f.write(f"\nBuilt in the container linux/Containerfile makes:\n\n"
                    + (HERE / "Containerfile").read_text(encoding="utf-8") + f"\nOpenCV, built from {sdist.name}:\n{said}")
    return win.make(programs, out, version, commit, python, args.sources, {x.lower() for x in args.allow_pending},
                    LINUX, tar_bundle, more)


def manifest_version(manifest: dict) -> str:
    [c] = [c for c in manifest["components"] if c["name"] == "OpenCV"]
    return c["sdist"].split("==")[1]


def container(tree: Path, out: Path, sources: Path | None, more: list[str], jobs: int) -> list[str]:
    """The command that builds `tree` (an export of the commit) inside IMAGE."""
    return ["podman", "run", "--rm", "--volume", f"{tree}:/source", "--volume", f"{out}:/out",
            *(["--volume", f"{sources}:/sources:ro"] if sources else []), "--env", f"JOBS={jobs}", IMAGE,
            "python3", "/source/linux/build.py", "--inside", "--out", "/out",
            *(["--sources", "/sources"] if sources else []), *more]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, help="where everything this run writes goes")
    ap.add_argument("--sources", type=Path, default=None,
                    help="the folder holding the third-party source archives third-party-sources.json names")
    ap.add_argument("--commit", default=None, help="the commit the source must be")
    ap.add_argument("--allow-pending", action="append", default=[], metavar="NAME",
                    help="release with this component's source still pending, recorded in ALLOWED-PENDING.txt")
    ap.add_argument("--reuse", action="store_true", help="keep OpenCV's wheel from an earlier run")
    ap.add_argument("--jobs", type=int, default=8, help="compilers at once, for Python and OpenCV (default 8)")
    ap.add_argument("--sources-md", action="store_true", help="write linux/SOURCES.md and stop")
    ap.add_argument("--inside", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.sources_md:
        LINUX.sources.write_text(win.render_sources(win.load_manifest(LINUX.manifest), LINUX), encoding="utf-8")
        say(f"wrote {LINUX.sources}")
        return 0
    if args.out is None:
        ap.error("--out is required")
    out = args.out.resolve()
    try:
        commit = win.source_commit(win.REPO, args.commit)
        if win.render_sources(win.load_manifest(LINUX.manifest), LINUX) != LINUX.sources.read_text(encoding="utf-8"):
            raise BuildStop("linux/SOURCES.md is not third-party-sources.json's: run linux/build.py --sources-md")
        if args.inside:
            return inside(args, out, commit, win.version_of_checkout())
        tree = win.REPO
        if (win.REPO / ".git").exists():
            tree = win.export_source(win.REPO, commit, out / "source")
        say(f"source: {tree} ({commit})")
        (out / "build").mkdir(parents=True, exist_ok=True)
        run(["podman", "build", "--build-arg", f"JOBS={args.jobs}", "--tag", IMAGE, tree / "linux"])
        more = ["--commit", commit, *(["--reuse"] if args.reuse else []),
                *(x for name in args.allow_pending for x in ("--allow-pending", name))]
        return subprocess.call(container(tree, out / "build", args.sources.resolve() if args.sources else None, more,
                                         args.jobs))
    except BuildStop as stop:
        print(f"[build] STOPPED: {stop}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
