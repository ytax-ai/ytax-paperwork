# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""What a release carries: the release check over a tree, the Windows build's source manifest and
release folder (the parts that run anywhere), and the Python package's license metadata. Every
value here is made up."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = _load("release_check", ROOT / "scripts" / "release_check.py")
build = _load("windows_build", ROOT / "windows" / "build.py")
NOTICE = ("# Copyright (c) 2026 TRIPLE J AI LLC\n# SPDX-License-Identifier: AGPL-3.0-only\n"
          "# Contains original software from the ytax project.\n")


def _tree(tmp_path, files):
    for rel in check.LICENSE_DOCS:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes((ROOT / rel).read_bytes())
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return tmp_path


# --- the release check ---------------------------------------------------------------------------

def test_a_clean_tree_has_no_findings(tmp_path):
    tree = _tree(tmp_path, {"src/a.py": NOTICE + "x = 1  # SSN 900-11-2222, EIN 00-1234567, info@ytax.ai\n",
                            "src/page/app.css": "/*\n" + NOTICE + "*/\n:root { --ink: #333333; --line: #1b1f24; }\n",
                            "README.md": "<!--\n" + NOTICE + "-->\nmail jordan@example.com, call 800-555-0100\n",
                            "data.json": "{}"})
    assert check.check_tree(tree) == []


@pytest.mark.parametrize("line, what", [
    ("asked by the oper" "ator, 2026-10-24", "names who asked"),
    ("as direct" "ive 100 says", "a directive's number"),
    ("decisi" "on 34 holds", "a decision's number"),
    ("see issue #" "11", "an issue's"),
    ("merged (#" "10)", "an issue's"),
    ("as the #" "10 rules say", "an issue's"),
    ("Addresses #" "8", "an issue's"),
    ("read by dragon" "tax-service", "another program"),
    ("the ytax-pr" "ep reader", "another program"),
    ("D-Yu-Asso" "ciates/ytax-paperwork", "the private repository"),
    ("in /mnt/sh" "are/ytax-runs", "a development machine's path"),
    ("in /ho" "me/builder/projects/ytax-paperwork", "a development machine's path"),
    ("SSN 512-" "44-7810", "a social security number"),
    ("TIN 512" "447810", "nine digits"),
    ("EIN 41-" "7731234", "an employer identification number"),
    ("mail jordan@" "gmail.com", "an e-mail address"),
    ("call (212) 41" "8-7731", "a telephone number"),
])
def test_each_finding_is_named_with_its_file_and_line(tmp_path, line, what):
    tree = _tree(tmp_path, {"src/a.py": NOTICE + "\n" + line + "\n"})
    [found] = check.check_tree(tree)
    assert found.startswith("src/a.py:5: ") and what in found, found


def test_files_a_release_never_holds(tmp_path):
    tree = _tree(tmp_path, {"tests/w2.pdf": b"%PDF-1.7", "pii-rules.json": "{}", "PRIVATE-redaction-report.json": "{}",
                            "ytax-paperwork-steps.jsonl": "", "ytax-intake-steps.jsonl": "",
                            "src/b.py": "import os\n", "src/c.py": NOTICE + "from ytax_pr" "ep.intake import x\n",
                            "lib.bin": b"\0\1\2", "LICENSE": "not the license\n"})
    for rel in ("legal/NOTICE.md",):
        (tree / rel).unlink()
    found = "\n".join(check.check_tree(tree))
    for said in ("tests/w2.pdf: a document file", "pii-rules.json: a working file",
                 "ytax-paperwork-steps.jsonl: a working file", "ytax-intake-steps.jsonl: a working file",
                 "PRIVATE-redaction-report.json: a working file", "src/b.py: no license notice",
                 "src/c.py: imports another program", "lib.bin: a binary file",
                 "LICENSE: not the GNU AGPL-3.0 text unchanged", "legal/NOTICE.md: missing"):
        assert said in found, (said, found)


def test_made_up_identifiers_pass_by_shape_or_exact_value():
    assert check.identifiers("900-11-2222 000-12-3456 666-12-3456 512-00-1234 512-44-0000") == []
    assert check.identifiers("123-45-6789 123456789 987-65-4321 12-3456789 001234567 00-1234567") == []
    assert check.identifiers("me@example.org, x@mail.example, 800-555-0100, 212-555-0100, 012-418-7731") == []
    assert check.identifiers("sha256 44075a84e329db55b9bef5f342a70fd26d69e48ad1d33cb89d9664581c641156") == []
    assert check.identifiers("ordinal 1,234,567,890 and 41,770.30 and 2026-10-24") == []


@pytest.mark.parametrize("line, what", [
    ("ssn = 5124" "47810.", "nine digits"),                      # nine digits at a sentence's end
    ("ssn: 5124" "47810, next", "nine digits"),
    ("ssn 512 4" "4 7810", "a social security number"),          # spaced
    ("ssn 512\u201144\u20117810", "a social security number"),  # non-breaking hyphens
    ("ssn 512\u201344\u20137810", "a social security number"),  # en dashes
    ("ssn 512-\u200b44-7810", "a social security number"),     # a zero-width space inside
    ("itin 912-7" "0-1234", "a social security number"),         # an ITIN's shape: 9xx, group 70
    ("itin 9127" "01234", "nine digits"),
    ("tel 21286" "75309", "a telephone number"),
    ("tel 212 86" "7 5309", "a telephone number"),
    ("tel 212.86" "7.5309", "a telephone number"),
    ("in C:\\Us" "ers\\builder\\x", "a development machine's path"),
    ("in /ho" "me/builder/work", "a development machine's path"),
    ("in /Us" "ers/builder/x", "a development machine's path"),
    ("ein 9123" "45678", "nine digits"),                      # an EIN run together
    ("SSN5124" "47810", "nine digits"),                       # beside a letter
    ("acct 5124" "47810-1", "nine digits"),
    ("tel 212-555-1" "212", "a telephone number"),            # 555, but not 0100 to 0199
    ("see GH-" "12", "an issue's"),
    ("see pull/" "12", "an issue's"),
    ("PR " "12 fixed it", "an issue's"),
])
def test_identifier_and_path_shapes_in_any_form_are_found(tmp_path, line, what):
    tree = _tree(tmp_path, {"src/a.py": NOTICE + "\n" + line + "\n"})
    found = check.check_tree(tree)
    assert found and all(f.startswith("src/a.py:5: ") for f in found) and any(what in f for f in found), found


def test_nine_hundreds_pass_only_outside_the_itin_groups():
    # 9xx is never an SSN; with a group of 50-65, 70-88, 90-92 or 94-99 it is an ITIN's shape
    assert check.identifiers("900-11-2222 912-00-1234 999-93-1234 900112222") == []
    for itin in ("900-5" "0-2222", "912-6" "5-1234", "999-8" "8-1234", "900-9" "0-1234", "900-9" "4-1234", "9009" "92222"):
        assert check.identifiers(itin), itin


def test_an_authors_address_passes_only_in_a_third_party_license_text(tmp_path):
    line = "Written by Someone <someone@university" + ".edu>\n"
    tree = _tree(tmp_path, {"windows/licenses/A.txt": line, "src/a.py": NOTICE + "# " + line})
    assert check.check_tree(tree) == ["src/a.py:4: an e-mail address"]


def test_an_exported_tree_is_checked_whole(tmp_path):
    # what a development checkout keeps out of sight (out/, tmp/, build/) is in an archive's tree
    tree = _tree(tmp_path, {"out/pii-rules.json": "{}", "tmp/real.pdf": b"%PDF", "build/notes.md": "x\n",
                            "dist/a.py": NOTICE + "y = 1\n", ".venv/b.py": NOTICE + "z = 1\n"})
    found = "\n".join(check.check_tree(tree))
    for said in ("out/pii-rules.json: a working file", "tmp/real.pdf: a document file", "build/notes.md: no license"):
        assert said in found, (said, found)
    assert "dist/a.py" not in found and ".venv/b.py" not in found


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="no git history to export")
def test_this_repository_head_is_clean_and_leaves_the_development_files_out(tmp_path):
    tree = check.export("HEAD", tmp_path)
    assert check.check_tree(tree) == []
    for gone in ("CLAUDE.md", "docs/MEASURING.md", "scripts/roundtrip.py", "scripts/redact_roundtrip.py",
                 "tests/test_roundtrip.py"):
        assert not (tree / gone).exists(), gone
    assert (tree / "scripts" / "release_check.py").is_file() and (tree / "docs" / "PUBLIC-SNAPSHOT.md").is_file()


def test_the_check_runs_as_a_script(tmp_path):
    tree = _tree(tmp_path, {"src/a.py": NOTICE + "x = 1\n"})
    run = subprocess.run([sys.executable, str(ROOT / "scripts" / "release_check.py"), "--tree", str(tree)],
                         capture_output=True, text=True)
    assert run.returncode == 0 and "0 findings" in run.stderr, run.stderr
    (tree / "src" / "b.py").write_text(NOTICE + "x = 'Addresses #" "1'\n")
    run = subprocess.run([sys.executable, str(ROOT / "scripts" / "release_check.py"), "--tree", str(tree)],
                         capture_output=True, text=True)
    assert run.returncode == 1 and run.stdout.startswith("src/b.py:4:"), run.stdout


# --- the Windows build's sources ------------------------------------------------------------------

def test_windows_licenses_include_paddleocr_model_attribution(tmp_path, monkeypatch):
    responses = iter([json.dumps([{"name": "rapidocr", "version": "3.9.2",
                                   "license": "Apache-2.0", "files": []}]), "[]"])
    monkeypatch.setattr(build, "run", lambda command: next(responses))
    build.licenses(Path("python"), tmp_path)
    folder = tmp_path / "licenses" / "rapidocr-3.9.2"
    assert (folder / "Apache-2.0.txt").is_file()
    notice = (folder / "PaddleOCR-NOTICE.txt").read_text(encoding="utf-8")
    assert "Baidu" in notice and "PaddleOCR" in notice and "Apache License, Version 2.0" in notice
    assert "PaddleOCR-NOTICE.txt" in (tmp_path / "THIRD-PARTY-NOTICES.txt").read_text(encoding="utf-8")


def test_sources_md_is_the_manifests():
    assert (ROOT / "SOURCES.md").read_text(encoding="utf-8") == build.render_sources(build.load_manifest())


def test_the_manifest_names_what_the_constraints_pin():
    pins = dict(line.split("==") for line in (ROOT / "windows" / "constraints.txt").read_text().splitlines()
                if "==" in line and not line.startswith("#"))
    manifest = build.load_manifest()
    for c in manifest["components"]:
        if c.get("probe", "").startswith("dist:") or c.get("from_venv"):
            name = c.get("from_venv") or c["probe"][5:]
            assert pins[name] == c["version"], name
    project = (ROOT / "pyproject.toml").read_text()
    for name, version in re.findall(r'"([\w-]+)==([\w.]+)"', project):
        assert pins[name.lower()] == version, name
    assert pins["pyinstaller"] == build.PYINSTALLER.split("==")[1]
    assert {c["archive"] for c in manifest["components"] if c.get("archive")} == {
        "mupdf-1.28.2-source.tar.gz", "pymupdf-1.28.2-source.tar.gz", "geos-3.14.1.tar.bz2",
        "eigen-1d8b82b0740839c0de7f1242a3585e3390ff5f33.zip"}


def _package_with_texts(bundle, manifest):
    """A made-up package that holds every text the manifest says a component brings itself."""
    for c in manifest["components"]:
        for t in c.get("texts", []):
            at = bundle / "licenses" / t["at"]
            if not t.get("from") and not (ROOT / "windows" / "licenses" / t["at"]).is_file():
                at.parent.mkdir(parents=True, exist_ok=True)
                with open(at, "a", encoding="utf-8") as f:
                    f.write(t["says"] + "\n")
    (bundle / "THIRD-PARTY-NOTICES.txt").write_text("the packages\n", encoding="utf-8")
    return bundle


def test_the_text_of_every_built_in_part_is_in_the_package_or_the_build_stops(tmp_path):
    manifest = build.load_manifest()
    bundle = _package_with_texts(tmp_path / "bundle", manifest)
    with pytest.raises(build.BuildStop, match="Expat 2.8.5 in Python"):
        build.check_texts(manifest, bundle)
    build.add_texts(manifest, bundle, build.WINDOWS)
    build.check_texts(manifest, bundle)
    notices = (bundle / "THIRD-PARTY-NOTICES.txt").read_text(encoding="utf-8")
    for named in (r"Expat 2.8.5 (licenses\Python\Expat.txt)", "mpdecimal 4.0.0", "the Rubik font", "HarfBuzz"):
        assert named in notices, named
    held = bundle / "licenses" / "OpenCV" / "Rubik-OFL-1.1.txt"
    for text in ("", "another text"):
        held.write_text(text)
        with pytest.raises(build.BuildStop, match="the Rubik font in OpenCV"):
            build.check_texts(manifest, bundle)
    held.unlink()
    with pytest.raises(build.BuildStop, match="the Rubik font in OpenCV"):
        build.check_texts(manifest, bundle)


def test_the_build_stops_on_a_library_in_opencv_with_no_text_named():
    # as the Windows package of 1.0.0rc3 says it
    said = ("    3rdparty dependencies:       ittnotify libprotobuf libjpeg-turbo libwebp libpng libtiff libopenjp2 "
            "zlib libharfbuzz libclapack ipphal ippiw ippicv\n\n  OpenCV modules:\n")
    build.check_opencv_parts(build.load_manifest(), said)
    with pytest.raises(build.BuildStop, match=r"\['libnew'\]"):
        build.check_opencv_parts(build.load_manifest(), said.replace("zlib", "zlib libnew"))


def test_the_versions_shipped_must_be_the_manifests():
    manifest = build.load_manifest()
    found = {c["probe"]: c["version"] for c in manifest["components"] if c.get("probe")}
    build.check_versions(manifest, found)
    with pytest.raises(build.BuildStop, match="MuPDF: 1.28.3 shipped, 1.28.2 named"):
        build.check_versions(manifest, dict(found, mupdf="1.28.3"))


def test_every_native_file_belongs_to_a_component_and_ffmpeg_never(tmp_path):
    internal = tmp_path / "_internal"
    for rel in ("pymupdf/mupdfcpp64.dll", "Shapely.libs/geos_c-6dd9.dll", "cv2/cv2.pyd", "python313.dll",
                "_ctypes.pyd", "vcruntime140.dll", "pypdfium2_raw/pdfium.dll", "numpy.libs/libscipy_openblas64_-4e3.dll",
                "_cffi_backend.cp313-win_amd64.pyd"):
        (internal / rel).parent.mkdir(parents=True, exist_ok=True)
        (internal / rel).write_bytes(rel.encode())
    said = build.native_inventory(build.load_manifest(), internal)
    assert "pymupdf/mupdfcpp64.dll  (PyMuPDF)" in said and "Shapely.libs/geos_c-6dd9.dll  (GEOS)" in said
    assert "pypdfium2_raw/pdfium.dll  (PDFium)" in said and said.count("\n") == 11
    assert "_cffi_backend.cp313-win_amd64.pyd  (Other Python packages" in said and "_ctypes.pyd  (Python" in said
    (internal / "cv2" / "opencv_videoio_ffmpeg510_64.dll").write_bytes(b"x")
    (internal / "mystery.dll").write_bytes(b"x")
    with pytest.raises(build.BuildStop, match=r"never to ship: \['cv2/opencv_videoio_ffmpeg510_64.dll'\].*"
                                              r"names: \['mystery.dll'\]"):
        build.native_inventory(build.load_manifest(), internal)
    # Pillow's part that draws text has LGPL code in it and is never used
    (internal / "PIL").mkdir()
    (internal / "PIL" / "_imagingft.cp313-win_amd64.pyd").write_bytes(b"x")
    with pytest.raises(build.BuildStop, match=r"never to ship: \['PIL/_imagingft"):
        build.native_inventory(build.load_manifest(), internal)


# the native files the last Windows build shipped (a digest in a name as HASH)
SHIPPED = """_asyncio.pyd _bz2.pyd _cffi_backend.cp313-win_amd64.pyd _ctypes.pyd _decimal.pyd _elementtree.pyd
_hashlib.pyd _lzma.pyd _multiprocessing.pyd _overlapped.pyd _queue.pyd _socket.pyd _ssl.pyd _uuid.pyd _wmi.pyd
charset_normalizer/cd.cp313-win_amd64.pyd charset_normalizer/md.cp313-win_amd64.pyd
cryptography/hazmat/bindings/_rust.pyd cv2/cv2.pyd libcrypto-3.dll libffi-8.dll libssl-3.dll msvcp140.dll
MSVCP140_1.dll numpy/_core/_multiarray_tests.cp313-win_amd64.pyd numpy/_core/_multiarray_umath.cp313-win_amd64.pyd
numpy/_core/_simd.cp313-win_amd64.pyd numpy/fft/_pocketfft_umath.cp313-win_amd64.pyd
numpy/linalg/_umath_linalg.cp313-win_amd64.pyd numpy/linalg/lapack_lite.cp313-win_amd64.pyd
numpy/random/_common.cp313-win_amd64.pyd numpy/random/mtrand.cp313-win_amd64.pyd
numpy.libs/libscipy_openblas64_-HASH.dll numpy.libs/msvcp140-HASH.dll onnxruntime/capi/onnxruntime.dll
onnxruntime/capi/onnxruntime_providers_shared.dll onnxruntime/capi/onnxruntime_pybind11_state.pyd
PIL/_avif.cp313-win_amd64.pyd PIL/_imaging.cp313-win_amd64.pyd pyclipper/_pyclipper.cp313-win_amd64.pyd
pyexpat.pyd pymupdf/_extra.pyd pymupdf/_mupdf.pyd pymupdf/mupdfcpp64.dll pypdfium2_raw/pdfium.dll python3.dll
python313.dll select.pyd shapely/_geos.cp313-win_amd64.pyd shapely/lib.cp313-win_amd64.pyd
Shapely.libs/geos-HASH.dll Shapely.libs/geos_c-HASH.dll Shapely.libs/msvcp140-HASH.dll unicodedata.pyd
vcruntime140.dll vcruntime140_1.dll yaml/_yaml.cp313-win_amd64.pyd
PIL/_imagingcms.cp313-win_amd64.pyd PIL/_imagingmath.cp313-win_amd64.pyd
PIL/_imagingtk.cp313-win_amd64.pyd PIL/_webp.cp313-win_amd64.pyd
numpy/_core/_operand_flag_tests.cp313-win_amd64.pyd numpy/_core/_rational_tests.cp313-win_amd64.pyd
numpy/_core/_struct_ufunc_tests.cp313-win_amd64.pyd numpy/_core/_umath_tests.cp313-win_amd64.pyd
numpy/random/_bounded_integers.cp313-win_amd64.pyd numpy/random/_generator.cp313-win_amd64.pyd
numpy/random/_mt19937.cp313-win_amd64.pyd numpy/random/_pcg64.cp313-win_amd64.pyd
numpy/random/_philox.cp313-win_amd64.pyd numpy/random/_sfc64.cp313-win_amd64.pyd
numpy/random/bit_generator.cp313-win_amd64.pyd shapely/_geometry_helpers.cp313-win_amd64.pyd""".split()


def _internal(tmp_path, names):
    internal = tmp_path / "_internal"
    for rel in names:
        (internal / rel).parent.mkdir(parents=True, exist_ok=True)
        (internal / rel).write_bytes(rel.encode())
    return internal


def test_every_native_file_the_last_build_shipped_is_named_and_a_new_one_deeper_is_not(tmp_path):
    said = build.native_inventory(build.load_manifest(), _internal(tmp_path / "a", SHIPPED))
    assert said.count("\n") == len(SHIPPED) + 2 and "(None)" not in said
    # a pattern holds the files of its own folder only: a new library deeper in a package's folder
    # is named by no component, and stops the build
    deeper = ["numpy/_core/sub/libnew.dll", "cv2/sub/libgpl.dll", "pymupdf/anything/lgpl.dll", "PIL/x/y.pyd"]
    with pytest.raises(build.BuildStop) as stop:
        build.native_inventory(build.load_manifest(), _internal(tmp_path / "b", SHIPPED + deeper))
    for rel in deeper:
        assert rel in str(stop.value), rel


def test_a_pattern_matches_a_folder_at_a_time():
    assert build.matches("numpy/_core/x.pyd", "numpy/_core/*")
    assert not build.matches("numpy/_core/sub/x.pyd", "numpy/_core/*")
    assert not build.matches("numpy/x.pyd", "numpy/*/*")
    assert build.matches("Shapely.libs/geos_c-1.dll", "Shapely.libs/geos_c-*.dll")


def test_the_version_the_program_says_must_be_the_builds():
    assert build.says_version("ytax-paperwork 1.0.0rc1", "1.0.0rc1")
    for said in ("ytax-paperwork 0.1.0.dev0", "something else 1.0.0rc1", "1.0.0rc1", "ytax-paperwork 1.0.0rc10"):
        assert not build.says_version(said, "1.0.0rc1"), said


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=Sample", "-c", "user.email=build@example.com",
                           *args], capture_output=True, text=True, check=True).stdout.strip()


def test_the_build_names_only_the_commit_its_source_is(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "a.py").write_text("x = 1\n")
    (repo / "COMMIT").write_text("$Format:%H$\n")
    (repo / ".gitattributes").write_text("COMMIT export-subst\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "one")
    head = _git(repo, "rev-parse", "HEAD")
    assert build.source_commit(repo, None) == head
    assert build.source_commit(repo, head[:12]) == head
    with pytest.raises(build.BuildStop, match="not the commit"):
        build.source_commit(repo, "c0ffee0")
    (repo / "a.py").write_text("x = 2\n")                 # a change not committed
    with pytest.raises(build.BuildStop, match="not committed"):
        build.source_commit(repo, None)
    (repo / "a.py").write_text("x = 1\n")
    (repo / "new.py").write_text("y = 1\n")               # a file not committed
    with pytest.raises(build.BuildStop, match="not committed"):
        build.source_commit(repo, None)
    # a git archive of it names its commit in COMMIT (export-subst)
    exported = check.export("HEAD", tmp_path / "exported", repo)
    assert build.source_commit(exported, None) == head
    with pytest.raises(build.BuildStop, match="not the commit"):
        build.source_commit(exported, "c0ffee0")
    # a tree neither a checkout nor an archive: no commit can be named for it
    (tmp_path / "loose").mkdir()
    with pytest.raises(build.BuildStop, match="neither"):
        build.source_commit(tmp_path / "loose", "c0ffee")


@pytest.mark.parametrize("given", ["c0ffee", "zzzzzzz", "", "0000000"])
def test_a_commit_given_is_seven_hex_characters_or_more_and_the_sources(tmp_path, given):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "a.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "one")
    head = _git(repo, "rev-parse", "HEAD")
    assert build.source_commit(repo, head[:7]) == head == build.source_commit(repo, head.upper())
    with pytest.raises(build.BuildStop, match="--commit"):
        build.source_commit(repo, given)


def _repo_to_build(tmp_path):
    """A checkout shaped like this one's: a source file, an ignored folder beside it and in it."""
    repo = tmp_path / "repo"
    (repo / "src" / "pkg").mkdir(parents=True)
    (repo / "windows").mkdir()
    _git(repo, "init", "-q")
    (repo / "src" / "pkg" / "a.py").write_text("x = 1\n")
    (repo / "windows" / "build.py").write_text("# builds\n")
    (repo / "COMMIT").write_text("$Format:%H$\n")
    (repo / ".gitattributes").write_text("COMMIT export-subst\n")
    (repo / ".gitignore").write_text("tmp/\nbuild/\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "one")
    for ignored in ("tmp/private.txt", "build/lib/pkg/a.py", "src/pkg/build/x.py", "windows/tmp/y.txt"):
        (repo / ignored).parent.mkdir(parents=True, exist_ok=True)
        (repo / ignored).write_text("never shipped\n")
    return repo, _git(repo, "rev-parse", "HEAD")


def test_the_source_is_exported_from_the_commit_never_the_working_tree(tmp_path):
    repo, head = _repo_to_build(tmp_path)
    tree = build.export_source(repo, head, tmp_path / "out")
    files = sorted(str(f.relative_to(tree)).replace("\\", "/") for f in tree.rglob("*") if f.is_file())
    assert files == [".gitattributes", ".gitignore", "COMMIT", "src/pkg/a.py", "windows/build.py"], files
    assert (tree / "COMMIT").read_text().strip() == head
    # made anew each time: nothing an earlier export left stays
    (tree / "stale.txt").write_text("x")
    assert not (build.export_source(repo, head, tmp_path / "out") / "stale.txt").exists()


def test_the_source_zip_builds_itself(tmp_path):
    repo, head = _repo_to_build(tmp_path)
    tree = build.export_source(repo, head, tmp_path / "out")
    target = build.source_zip(tmp_path / "rel" / "ytax-paperwork-9-source.zip", "9", head, tree)
    with zipfile.ZipFile(target) as z:
        names = z.namelist()
        z.extractall(tmp_path / "unpacked")
    assert not any("never" in (tmp_path / "unpacked" / n).read_text() for n in names if not n.endswith("/")), names
    unpacked = tmp_path / "unpacked" / "ytax-paperwork-9-source"
    assert build.source_commit(unpacked, None) == head == build.source_commit(unpacked, head[:7])
    assert json.loads((unpacked / "VERSION.json").read_text()) == {"version": "9", "commit": head}
    # this checkout's own source zip names its commit too, whatever its COMMIT file holds
    with zipfile.ZipFile(build.source_zip(tmp_path / "own" / "s.zip", "9", "a" * 40)) as z:
        assert z.read("s/COMMIT").decode().strip() == "a" * 40


def test_a_build_from_a_checkout_runs_from_its_commits_export(tmp_path, monkeypatch):
    repo, head = _repo_to_build(tmp_path)
    calls = []
    monkeypatch.setattr(build, "REPO", repo)
    monkeypatch.setattr(build.sys, "platform", "win32")
    monkeypatch.setattr(build.subprocess, "call", lambda cmd, **kw: calls.append(cmd) or 3)
    assert build.main(["--out", str(tmp_path / "out"), "--allow-pending", "Eigen"]) == 3
    [cmd] = calls
    tree = tmp_path / "out" / "source" / f"ytax-paperwork-{head[:12]}"
    assert cmd[1:] == [str(tree / "windows" / "build.py"), "--out", str(tmp_path / "out"), "--allow-pending", "Eigen",
                       "--commit", head]
    assert (tree / "COMMIT").read_text().strip() == head


def test_the_readme_names_a_source_released_pending():
    # a synthetic manifest: the real one has nothing pending since Eigen's source was pinned
    manifest = {"components": [
        {"name": "Epsilon", "version": "5.0", "license": "MPL-2.0", "in": "compiled into epsilon.dll",
         "pending": "its source from example.org", "upstream": "https://example.org/epsilon"}]}
    assert "Epsilon" not in build.readme("9", manifest, set())
    text = build.readme("9", manifest, {"epsilon"})
    assert "Epsilon" in text and "MPL-2.0" in text and "not beside" in text.casefold(), text
    assert "Epsilon" not in build.readme("9", build.load_manifest(), {"epsilon"})


def test_this_repository_stamps_its_commit_in_an_archive():
    # in a checkout, the placeholder; in a git archive of it (this suite run from one), the commit
    stamp = (ROOT / "COMMIT").read_text().strip()
    assert stamp == "$Format:%H$" if (ROOT / ".git").exists() else re.fullmatch(r"[0-9a-f]{40}", stamp), stamp
    assert "COMMIT export-subst" in (ROOT / ".gitattributes").read_text()


def test_every_copyleft_archive_is_pinned_and_nothing_is_pending():
    # Eigen (MPL-2.0, compiled into onnxruntime.dll) and GEOS (LGPL-2.1) were the last two:
    # their archives are pinned by sha256 since 2026-12-07, so a release needs no --allow-pending.
    manifest = build.load_manifest()
    [eigen] = [c for c in manifest["components"] if c["name"] == "Eigen"]
    assert eigen["license"] == "MPL-2.0" and not eigen.get("pending")
    for c in manifest["components"]:
        assert not c.get("pending"), c["name"]
        if c.get("archive"):
            assert re.fullmatch(r"[0-9a-f]{64}", c.get("sha256") or ""), c["name"]


def _manifest(tmp_path, archive_bytes):
    import hashlib
    return {"components": [
        {"name": "Alpha", "version": "1.0", "license": "AGPL-3.0-or-later", "archive": "alpha-1.0.tar.gz",
         "sha256": hashlib.sha256(archive_bytes).hexdigest(), "upstream": "https://example.org/alpha"},
        {"name": "Beta", "version": "2.0", "license": "LGPL-2.1-or-later", "archive": "beta-2.0.tar.bz2",
         "sha256": None, "upstream": "https://example.org/beta"},
        {"name": "gamma", "version": "3.0", "license": "MPL-2.0", "from_venv": "gamma", "upstream": "x"},
        {"name": "Delta", "version": "4.0", "license": "MIT", "upstream": "https://example.org/delta"},
        {"name": "Epsilon", "version": "5.0", "license": "MPL-2.0", "pending": "its source from example.org",
         "upstream": "https://example.org/epsilon"}]}


def test_a_source_zip_made_of_installed_files_is_the_same_from_every_build(tmp_path):
    """The Windows and the Linux package are offered on one page: one name there has one checksum,
    whatever the files' dates, their modes and the order they are found in."""
    manifest = {"components": [{"name": "gamma", "version": "3.0", "license": "MPL-2.0", "from_venv": "gamma",
                                "upstream": "x"}]}
    zips = []
    for n, (date, mode) in enumerate(((1_600_000_000, 0o644), (1_700_000_000, 0o600))):
        files = []
        for name in ("a.py", "b.py"):
            f = tmp_path / str(n) / name
            f.parent.mkdir(exist_ok=True)
            f.write_text(f"print({name!r})\n")
            f.chmod(mode)
            os.utime(f, (date, date))
            files.append([f"gamma/{name}", str(f)])
        folder, _ = build.release(tmp_path / f"out{n}", "1.0.0rc1", "c0ffee", None, None, manifest,
                                  files_of=lambda name, files=files[::-1] if n else files: files)
        zips.append((folder / "gamma-3.0-source.zip").read_bytes())
    assert zips[0] == zips[1]


def test_the_release_folder_holds_each_source_or_names_what_it_lacks(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "alpha-1.0.tar.gz").write_bytes(b"alpha source")
    module = tmp_path / "gamma.py"
    module.write_text("print('gamma')\n")
    manifest = _manifest(tmp_path, b"alpha source")
    out = tmp_path / "out"
    (out / "release").mkdir(parents=True)
    (out / "release" / "stale-from-an-earlier-run.zip").write_bytes(b"old")      # the folder starts empty
    package = out / "ytax-paperwork-1.0.0rc1-windows-x64.zip"
    with zipfile.ZipFile(package, "w") as z:
        z.writestr("ytax-paperwork/ytax-paperwork.exe", b"the package")
    folder, lacking = build.release(out, "1.0.0rc1", "c0ffee", None, sources, manifest,
                                    files_of=lambda name: [[f"{name}/__init__.py", str(module)]], package=package)
    assert [x.split(" ")[0] for x in lacking] == ["beta-2.0.tar.bz2", "Epsilon"]
    held = sorted(p.name for p in folder.iterdir())
    # lacking a source: the package is not put beside the sources
    assert held == ["MISSING-SOURCES.txt", "SHA256SUMS.txt", "SOURCES.md", "alpha-1.0.tar.gz",
                    "gamma-3.0-source.zip", "ytax-paperwork-1.0.0rc1-source.zip"]
    with zipfile.ZipFile(folder / "ytax-paperwork-1.0.0rc1-source.zip") as z:
        names = z.namelist()
        assert json.loads(z.read("ytax-paperwork-1.0.0rc1-source/VERSION.json")) == {"version": "1.0.0rc1",
                                                                                   "commit": "c0ffee"}
        for needed in ("LICENSE", "LICENSING.md", "legal/NOTICE.md", "CHANGELOG.md", "SOURCES.md",
                       "windows/build.py", "src/ytax_paperwork/redact.py"):
            assert f"ytax-paperwork-1.0.0rc1-source/{needed}" in names, needed
    with zipfile.ZipFile(folder / "gamma-3.0-source.zip") as z:
        assert z.namelist() == ["gamma-3.0-source/gamma/__init__.py"]
    sums = (folder / "SHA256SUMS.txt").read_text()
    assert "  alpha-1.0.tar.gz" in sums and "  SOURCES.md" in sums and "MISSING" not in sums

    # the archive found but its sha256 not pinned: still lacking, its digest named
    (sources / "beta-2.0.tar.bz2").write_bytes(b"beta source")
    _, lacking = build.release(out, "1.0.0rc1", "c0ffee", None, sources, manifest, files_of=lambda name: [])
    assert "is not pinned" in lacking[0]
    # pinned: complete, and the note of what was missing is gone
    import hashlib
    manifest["components"][1]["sha256"] = hashlib.sha256(b"beta source").hexdigest()
    folder, lacking = build.release(out, "1.0.0rc1", "c0ffee", None, sources, manifest, files_of=lambda name: [],
                                    package=package)
    assert [x.split(" ")[0] for x in lacking] == ["Epsilon"] and not (folder / package.name).exists()
    # what is still pending is allowed by name: recorded beside the release; complete, the package
    # goes in last
    folder, lacking = build.release(out, "1.0.0rc1", "c0ffee", None, sources, manifest, files_of=lambda name: [],
                                    package=package, allow_pending={"epsilon"})
    assert lacking == [] and not (folder / "MISSING-SOURCES.txt").exists() and (folder / "beta-2.0.tar.bz2").is_file()
    assert (folder / package.name).read_bytes() == package.read_bytes()
    assert "Epsilon" in (folder / "ALLOWED-PENDING.txt").read_text()
    assert f"  {package.name}" in (folder / "SHA256SUMS.txt").read_text()
    # an archive whose bytes are not the pinned ones stops the build
    (sources / "alpha-1.0.tar.gz").write_bytes(b"another alpha")
    with pytest.raises(build.BuildStop, match="alpha-1.0.tar.gz: sha256"):
        build.release(out, "1.0.0rc1", "c0ffee", None, sources, manifest, files_of=lambda name: [])
    # no --sources: every archive lacking
    _, lacking = build.release(tmp_path / "out2", "1.0.0rc1", "c0ffee", None, None, manifest, files_of=lambda n: [])
    assert len(lacking) == 3


def test_a_source_zip_from_the_venv_holds_only_what_is_inside_site_packages(tmp_path):
    # pip records a console script's launcher beside site-packages (../../Scripts/<name>.exe); zipped
    # as it stands, the entry would climb out of the folder the zip unpacks into
    module = tmp_path / "gamma.py"
    module.write_text("print('gamma')\n")
    launcher = tmp_path / "gamma.exe"
    launcher.write_bytes(b"a made-up launcher")
    manifest = {"components": [{"name": "Gamma", "version": "3.0", "license": "LGPL-3.0", "from_venv": "gamma",
                                "upstream": "https://example.org/gamma"}]}
    installed = [["gamma/__init__.py", str(module)], ["../../Scripts/gamma.exe", str(launcher)],
                 ["gamma/../../../bin/gamma", str(launcher)], ["/usr/bin/gamma", str(launcher)]]
    folder, lacking = build.release(tmp_path / "out", "1.0.0rc1", "c0ffee", None, None, manifest,
                                    files_of=lambda name: installed)
    assert lacking == []
    for zipped in folder.glob("*.zip"):
        with zipfile.ZipFile(zipped) as z:
            names = z.namelist()
        assert names and not [n for n in names if n.startswith("/") or ".." in n.split("/")], (zipped.name, names)
    with zipfile.ZipFile(folder / "gamma-3.0-source.zip") as z:
        assert z.namelist() == ["gamma-3.0-source/gamma/__init__.py"]


@pytest.mark.parametrize("entry", ["../Scripts/tqdm.exe", "a/../../b.txt", "/etc/x", "C:/x.txt", "a\\..\\..\\b"])
def test_the_build_stops_on_any_zip_it_writes_with_an_entry_outside_its_folder(tmp_path, entry):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("bad/ok.txt", "fine")
        info = zipfile.ZipInfo("x")
        info.filename = entry                      # as stored, past what ZipFile.write would normalize
        z.writestr(info, "out")
    with pytest.raises(build.BuildStop, match="outside its folder"):
        build.safe_zip(bad)
    # a release folder holding it (the package's place) stops the release too
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(build.BuildStop, match="bad.zip holds entries outside its folder"):
        build.release(out, "1.0.0rc1", "c0ffee", None, None, {"components": []}, files_of=lambda n: [], package=bad)
    good = tmp_path / "good.zip"
    with zipfile.ZipFile(good, "w") as z:
        z.writestr("good/a..b.txt", "a name with two dots is not a climb")
    assert build.safe_zip(good) == good


def test_the_venv_file_list_leaves_out_what_is_outside_site_packages(tmp_path):
    # the script the build runs in its venv, run here over a made-up installed distribution
    site = tmp_path / "site"
    info = site / "gamma-3.0.dist-info"
    info.mkdir(parents=True)
    (site / "gamma").mkdir()
    (site / "gamma" / "__init__.py").write_text("")
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: gamma\nVersion: 3.0\n")
    (info / "RECORD").write_text("gamma/__init__.py,,\n../../Scripts/gamma.exe,,\ngamma-3.0.dist-info/METADATA,,\n"
                                 "gamma-3.0.dist-info/RECORD,,\n")
    run = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv.pop(1)); "
                          "exec(sys.argv.pop(1))", str(site), build._FILES, "gamma"],
                         capture_output=True, text=True, check=True)
    assert [rel for rel, _ in json.loads(run.stdout)] == ["gamma/__init__.py", "gamma-3.0.dist-info/METADATA"]


def test_the_build_stops_without_a_commit_and_writes_sources_md(tmp_path, monkeypatch):
    monkeypatch.setattr(build.sys, "platform", "win32")
    monkeypatch.setattr(build, "REPO", tmp_path)               # neither a checkout nor an archive
    assert build.main(["--out", str(tmp_path / "out")]) == 2
    assert build.main(["--sources-md"]) == 0
    assert (tmp_path / "SOURCES.md").read_text(encoding="utf-8") == build.render_sources(build.load_manifest())


def test_the_builds_printed_names_are_redacted_whole(tmp_path):
    # the sample the Windows build checks its programs on: a soft hyphen, a split over two text
    # blocks, a ligature; the same check, here with the library
    from ytax_paperwork.redact import redact_folder, parse_rules
    import pymupdf
    (tmp_path / "originals").mkdir()
    subprocess.run([sys.executable, "-c", build._SAMPLE, str(tmp_path)], check=True)
    (tmp_path / "originals" / "w2.pdf").unlink()
    (tmp_path / "originals" / "w2-photo.png").unlink()
    (tmp_path / "printed" / "statement.pdf").replace(tmp_path / "originals" / "statement.pdf")
    rules = parse_rules({"configured": True, "literals": ["Jordan Sample", "Casey Example", "Riley Griffin"]})
    [copy] = redact_folder(tmp_path, rules)["files"]
    assert copy["status"] == "written" and not copy["still_matching"], copy
    with pymupdf.open(tmp_path / "originals" / "statement.pdf") as doc:
        before = doc[0].get_text()
    assert "Jor-dan" in before and "\ufb03" in before and "Exam-" in before
    with pymupdf.open(tmp_path / "redacted" / copy["output"]) as doc:
        printed = doc[0].get_text()
    text = printed.casefold()
    assert [p for p in ("jor", "sample", "casey", "exam", "ple", "riley", "gri") if p in text] == []
    assert "\ufb03" not in printed
    assert "321.09" in text and "recipient's name" in text


# --- the Python package ---------------------------------------------------------------------------

def _setuptools_77():
    try:
        import setuptools
    except ImportError:
        return False
    return tuple(int(x) for x in setuptools.__version__.split(".")[:2]) >= (77, 0)


@pytest.mark.skipif(not _setuptools_77(), reason="setuptools 77 or later is not installed here")
def test_the_sdist_and_the_wheel_say_agpl_and_carry_the_license_documents(tmp_path, monkeypatch):
    import shutil
    from setuptools import build_meta
    monkeypatch.chdir(ROOT)
    left = [d for d in ("build", "src/ytax_paperwork.egg-info") if not (ROOT / d).exists()]
    try:
        sdist = tmp_path / build_meta.build_sdist(str(tmp_path))
        wheel = tmp_path / build_meta.build_wheel(str(tmp_path))
    finally:
        for d in left:                       # what the build leaves in the checkout, taken away
            shutil.rmtree(ROOT / d, ignore_errors=True)
    with tarfile.open(sdist) as t:
        names = {n.split("/", 1)[1] for n in t.getnames() if "/" in n}
        meta = t.extractfile(next(n for n in t.getnames() if n.endswith("/PKG-INFO"))).read().decode()
    for needed in ("LICENSE", "LICENSING.md", "legal/ADDITIONAL-TERMS.md", "legal/COMMERCIAL-LICENSING.md",
                   "legal/COMPONENT-SCOPE.md", "legal/NOTICE.md", "src/ytax_paperwork/redact.py"):
        assert needed in names, needed
    assert "CLAUDE.md" not in names and "tests/test_roundtrip.py" not in names
    assert "CHANGELOG.md" in names and "SOURCES.md" in names
    with zipfile.ZipFile(wheel) as z:
        wnames = z.namelist()
        wmeta = z.read(next(n for n in wnames if n.endswith(".dist-info/METADATA"))).decode()
    for text in (meta, wmeta):
        assert "License-Expression: AGPL-3.0-only" in text
        for f in ("LICENSE", "LICENSING.md", "legal/NOTICE.md"):
            assert f"License-File: {f}" in text, f
    for f in ("LICENSE", "LICENSING.md", "legal/ADDITIONAL-TERMS.md", "legal/NOTICE.md"):
        assert any(n.endswith(f".dist-info/licenses/{f}") for n in wnames), f
    assert "Version: 1.0.0rc6" in wmeta
