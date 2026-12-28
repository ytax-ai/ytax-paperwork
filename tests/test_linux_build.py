# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""The Linux package's build (linux/build.py): the parts that run anywhere. Every value is made up."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import runpy
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("linux_build", ROOT / "linux" / "build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)
win = build.win
ELF = b"\x7fELF made up"


def manifest():
    return win.load_manifest(build.LINUX.manifest)


def test_sources_md_is_the_manifests_and_speaks_of_linux():
    text = (ROOT / "linux" / "SOURCES.md").read_text(encoding="utf-8")
    assert text == win.render_sources(manifest(), build.LINUX)
    assert "Linux package" in text and "Windows" not in text and ".dll" not in text and ".pyd" not in text


def test_the_versions_are_the_windows_packages_and_the_constraints():
    pins = dict(line.split("==") for line in win.CONSTRAINTS.read_text().splitlines() if re.match(r"[\w.-]+==", line))
    windows = {c["name"]: c for c in win.load_manifest()["components"]}
    for c in manifest()["components"]:
        if c["name"] in windows:
            assert c["version"] == windows[c["name"]]["version"], c["name"]
            assert c.get("sha256") == windows[c["name"]].get("sha256"), c["name"]
        if c.get("sdist"):
            name, version = c["sdist"].split("==")
            assert pins[name] == version and re.fullmatch(r"[0-9a-f]{64}", c["sdist_sha256"])
    # what is on Windows only is not said of Linux
    assert set(windows) - {c["name"] for c in manifest()["components"]} == {"Microsoft Visual C++ runtime"}


def test_every_copyleft_source_is_pinned_and_nothing_is_pending():
    held = {c["name"] for c in manifest()["components"] if c.get("sha256") or c.get("from_venv")}
    assert held == {"MuPDF", "PyMuPDF", "GEOS", "Eigen", "certifi", "tqdm"}
    assert not [c["name"] for c in manifest()["components"] if c.get("pending")]


def _internal(tmp_path, names):
    internal = tmp_path / "_internal"
    for rel in names:
        (internal / rel).parent.mkdir(parents=True, exist_ok=True)
        (internal / rel).write_bytes(ELF + rel.encode())
    return internal


def test_native_files_are_known_by_what_they_are_and_each_belongs_to_a_component(tmp_path):
    names = ["shapely.libs/libgeos-HASH.so.3.14.1", "pymupdf/libmupdf.so.28.2", "libpython3.13.so.1.0", "libz.so.1",
             "python3.13/lib-dynload/_json.cpython-313-x86_64-linux-gnu.so", "cv2/cv2.abi3.so"]
    internal = _internal(tmp_path, names)
    (internal / "notes.so").write_text("not a library")
    (internal / "libgeos.so").symlink_to("shapely.libs/libgeos-HASH.so.3.14.1")
    said = win.native_inventory(manifest(), internal, build.LINUX)
    assert "libgeos-HASH.so.3.14.1  (GEOS)" in said and "cv2.abi3.so  (OpenCV)" in said
    assert said.count("  (") == len(names) and "notes.so" not in said and "_internal/" in said


@pytest.mark.parametrize("name", ["cv2/libavcodec-HASH.so.63", "cv2/libavformat.so.63", "cv2/libswscale.so.10",
                                  "cv2/libQt5Core.so.5", "numpy.libs/libquadmath-HASH.so.0.0.0", "libssl.so.1.1",
                                  "libcrypto.so.1.1", "libreadline.so.8", "libstdc++.so.6", "libgcc_s.so.1"])
def test_what_is_never_shipped_stops_the_build(tmp_path, name):
    with pytest.raises(win.BuildStop, match=r"never to ship: \['" + re.escape(name)):
        win.native_inventory(manifest(), _internal(tmp_path, [name]), build.LINUX)
    with pytest.raises(win.BuildStop, match="no component"):
        win.native_inventory(manifest(), _internal(tmp_path / "b", ["cv2/sub/libnew.so"]), build.LINUX)


READELF = """ 0x0001 (NEEDED)  Shared library: [libc.so.6]
 0x0001 (NEEDED)  Shared library: [{needed}]
Version definition section '.gnu.version_d' contains 1 entry:
  0x001c: Rev: 1  Flags: none  Index: 2  Cnt: 1  Name: GLIBC_9.99
Version needs section '.gnu.version_r' contains 1 entry:
  0x0010:   Name: GLIBC_2.4  Flags: none  Version: 3
  0x0020:   Name: GLIBC_{glibc}  Flags: none  Version: 4
  0x0030:   Name: GLIBCXX_{glibcxx}  Flags: none  Version: 5
"""


def test_the_package_needs_only_what_old_systems_have(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    _internal(bundle, ["a.so", "libz.so.1"])

    def says(needed="libz.so.1", glibc="2.14", glibcxx="3.4.21"):
        monkeypatch.setattr(build, "_readelf", lambda f: READELF.format(needed=needed, glibc=glibc, glibcxx=glibcxx))
        return build.needs(bundle)
    said = says()
    assert "not in the package: libc.so.6\n" in said and "GLIBC_2.14" in said and "GLIBCXX_3.4.21" in said
    assert "libstdc++.so.6" in says("libstdc++.so.6") and "GLIBC_2.31" in says(glibc="2.31")
    for wrong, match in (({"needed": "libGL.so.1"}, "a.so needs libGL.so.1"), ({"glibc": "2.32"}, "GLIBC_2.32"),
                         ({"glibcxx": "3.4.29"}, "GLIBCXX_3.4.29")):
        with pytest.raises(win.BuildStop, match=match):
            says(**wrong)


def test_the_newest_version_is_by_number():
    assert build.newest("GLIBC_2.9 GLIBC_2.27 GLIBC_2.4") == (2, 27)
    assert build.newest("GLIBCXX_3.4.21 GLIBC_2.2.5", "GLIBCXX") == (3, 4, 21) and build.newest("") == ()


@pytest.mark.skipif(os.name == "nt", reason="the executable bit")
def test_the_archive_keeps_the_executable_bit_and_names_no_one(tmp_path):
    bundle = tmp_path / "ytax-paperwork-9-linux-x64"
    bundle.mkdir()
    (bundle / "ytax-paperwork").write_bytes(ELF)
    (bundle / "ytax-paperwork").chmod(0o700)
    (bundle / "README.txt").write_text("read")
    (bundle / "link").symlink_to("README.txt")
    target = build.tar_bundle(bundle, tmp_path)
    assert target.name == "ytax-paperwork-9-linux-x64.tar.gz"
    with tarfile.open(target) as t:
        held = {m.name.partition("/")[2]: m for m in t.getmembers()}
    assert held["ytax-paperwork"].mode == 0o755 and held["README.txt"].mode == 0o644 and held["link"].issym()
    assert {(m.uid, m.gid, m.uname, m.gname) for m in held.values()} == {(0, 0, "", "")}


@pytest.mark.parametrize("name, link", [("../x", None), ("/etc/x", None), ("other/x", None), ("p/x", "../../y"),
                                        ("p/x", "/etc/passwd")])
def test_the_build_stops_on_an_archive_that_leads_outside_its_folder(tmp_path, name, link):
    target = tmp_path / "p.tar.gz"
    with tarfile.open(target, "w:gz") as t:
        for n, to in (("p/a/ok", "../b"), (name, link)):
            m = tarfile.TarInfo(n)
            if to:
                m.type, m.linkname = tarfile.SYMTYPE, to
            t.addfile(m, io.BytesIO())
    with pytest.raises(win.BuildStop, match="outside its folder"):
        build.safe_tar(target)


def test_opencvs_licenses_are_those_of_what_was_built_in(tmp_path):
    sdist = tmp_path / "opencv.tar.gz"
    with tarfile.open(sdist, "w:gz") as t:
        for n in [f"cv/opencv/3rdparty/{part}/LICENSE" for part in build.OPENCV_PARTS] + [
                "cv/opencv/3rdparty/ffmpeg/license.txt", "cv/opencv/modules/imgproc/fonts/Rubik_OFL.txt", "cv/opencv/3rdparty/libpng/png.c",
                "cv/opencv/modules/core/3rdparty/SoftFloat/COPYING.txt"]:
            m = tarfile.TarInfo(n)
            m.size = 4
            t.addfile(m, io.BytesIO(b"text"))
    folder = tmp_path / "bundle" / "licenses" / "opencv-python-5"
    folder.mkdir(parents=True)
    build.opencv_licenses(sdist, tmp_path / "bundle", "5")
    assert {p.name for p in (folder / "built-in").iterdir()} == {*build.OPENCV_PARTS, "SoftFloat", "fonts"}
    assert not (folder / "built-in" / "libpng" / "png.c").exists()
    assert "without FFmpeg" in (folder / "BUILT-WITHOUT.txt").read_text()
    with tarfile.open(sdist, "w:gz"):
        pass
    with pytest.raises(win.BuildStop, match="no license text"):
        build.opencv_licenses(sdist, tmp_path / "bundle", "5")


def _source(tmp_path, change=lambda name, text: text):
    """A made-up Python source and OpenCV source that hold the texts, as comments."""
    python, sdist = tmp_path / "python", tmp_path / "cv.tar.gz"
    tmp_path.mkdir(exist_ok=True)
    sbom = []
    with tarfile.open(sdist, "w:gz") as t:
        t.addfile(tarfile.TarInfo("cv"), None)
        for c in manifest()["components"]:
            for part in c.get("texts", []):
                if part.get("sbom"):
                    sbom.append(dict(zip(("name", "versionInfo"), part["sbom"].split())))
                if not part.get("source"):
                    continue
                text = (ROOT / "windows" / "licenses" / part["from"]).read_text(encoding="utf-8")
                text = change(part["from"], text)
                if c["name"] == "OpenCV":
                    m = tarfile.TarInfo(f"cv/opencv/{part['source']}")
                    m.size = len(text.encode())
                    t.addfile(m, io.BytesIO(text.encode()))
                else:
                    at = python / part["source"]
                    at.parent.mkdir(parents=True, exist_ok=True)
                    at.write_text(text if at.suffix == ".rst" else "/* " + "\n".join(" * " + x for x in text.splitlines()) + "\n */\nint x;\n",
                                  encoding="utf-8")
    (python / "Misc").mkdir()
    (python / "Misc" / "sbom.spdx.json").write_text(json.dumps(
        {"packages": [*sbom, {"name": "macholib", "versionInfo": "1.0"}]}))
    return sdist, python


def test_the_license_texts_are_the_sources_word_for_word(tmp_path):
    build.texts_are_the_sources(manifest(), *_source(tmp_path / "same"))
    for changed, match in (("Python/Expat.txt", "Expat.txt is not Modules/expat/COPYING's"),
                           ("OpenCV/HarfBuzz.txt", "HarfBuzz.txt is not 3rdparty/harfbuzz/COPYING's")):
        found = _source(tmp_path / Path(changed).stem, lambda n, text: text[40:] if n == changed else text)
        with pytest.raises(win.BuildStop, match=match):
            build.texts_are_the_sources(manifest(), *found)


def test_the_build_stops_when_python_holds_a_part_the_manifest_does_not(tmp_path):
    sdist, python = _source(tmp_path)
    listed = json.loads((python / "Misc" / "sbom.spdx.json").read_text())
    listed["packages"].append({"name": "newlib", "versionInfo": "1"})
    (python / "Misc" / "sbom.spdx.json").write_text(json.dumps(listed))
    with pytest.raises(win.BuildStop, match="newlib"):
        build.texts_are_the_sources(manifest(), sdist, python)


def test_a_library_from_debian_is_the_version_named(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "run", lambda cmd: "9:0")
    with pytest.raises(win.BuildStop, match="zlib1g is 9:0 here"):
        build.debian(manifest(), tmp_path)


def test_the_readme_is_for_linux():
    text = win.readme("9", manifest(), set(), build.README)
    for said in ("./ytax-paperwork-gui", "type your working folder's full path", f"GNU C library {build.GLIBC}",
                 build.LINUX.named_source("9"), "linux/build.py"):
        assert said in text, said
    assert ".exe" not in text and "\\" not in text and "double-click" not in text and "{" not in text


def test_the_release_files_have_names_of_their_own():
    # both packages can be offered from one place
    linux, windows = build.LINUX, win.WINDOWS
    for field in ("name", "source_zip", "sources_name", "sums_name", "manifest", "sources"):
        assert getattr(linux, field) != getattr(windows, field), field


def test_the_build_runs_in_the_pinned_image_from_the_commit(tmp_path, monkeypatch):
    made = (ROOT / "linux" / "Containerfile").read_text(encoding="utf-8")
    assert re.search(r"^FROM docker\.io/library/python@sha256:[0-9a-f]{64}$", made, re.M)
    pinned, url = re.search(r"^ADD --checksum=sha256:([0-9a-f]{64}) (\S+)", made, re.M).groups()
    [python] = [c for c in manifest()["components"] if c["name"].startswith("Python and")]
    assert python["version"] == build.PYTHON and pinned in python["upstream"] and url in python["upstream"]
    asked = []
    monkeypatch.setattr(build, "run", asked.append)
    tree = tmp_path / "tree"
    (tree / "linux").mkdir(parents=True)
    (tree / "COMMIT").write_text("c0ffee" + "0" * 34)
    calls = []
    monkeypatch.setattr(win, "REPO", tree)
    monkeypatch.setattr(build.subprocess, "call", lambda cmd: calls.append(cmd) or 3)
    assert build.main(["--out", str(tmp_path / "out"), "--sources", str(tmp_path), "--allow-pending", "X"]) == 3
    [cmd] = calls
    assert asked[0][:2] == ["podman", "build"] and asked[0][-1] == tree / "linux"
    assert cmd[:3] == ["podman", "run", "--rm"] and build.IMAGE in cmd and f"{tree}:/source" in cmd
    assert cmd[-4:] == ["--commit", "c0ffee" + "0" * 34, "--allow-pending", "X"]
    (tree / "COMMIT").write_text("none")
    assert build.main(["--out", str(tmp_path / "out")]) == 2


@pytest.mark.parametrize("before", [None, "/opt/theirs"])
def test_what_the_programs_start_gets_the_library_path_as_it_was(monkeypatch, before):
    monkeypatch.setenv("LD_LIBRARY_PATH", "/package/_internal")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    if before:
        monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", before)
    runpy.run_path(str(ROOT / "linux" / "library_path.py"))
    assert os.environ.get("LD_LIBRARY_PATH") == before and "LD_LIBRARY_PATH_ORIG" not in os.environ


def test_the_record_of_a_trace_is_read_for_outside_addresses(monkeypatch):
    if not (ROOT / "scripts" / "linux_uat.py").exists():
        pytest.skip("a development-only script, not in this archive")
    pytest.importorskip("playwright.sync_api")
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import linux_uat
    quiet = ['7 connect(3, {sa_family=AF_INET, sin_port=htons(80), sin_addr=inet_addr("127.0.0.1")}, 16) = 0',
             '7 connect(3, {sa_family=AF_UNIX, sun_path="/run/x"}, 110) = -1',
             '7 socket(AF_INET, SOCK_STREAM, IPPROTO_IP) = 3',
             '7 connect(3, {sa_family=AF_INET6, inet_pton(AF_INET6, "::1", &sin6_addr)}, 28) = 0']
    loud = ['7 connect(3, {sa_family=AF_INET, sin_port=htons(53), sin_addr=inet_addr("192.0.2.1")}, 16) = 0',
            '7 connect(3, {sa_family=AF_INET6, inet_pton(AF_INET6, "2001:db8::1", &sin6_addr)}, 28) = 0',
            '7 sendto(3, "x", 1, 0, {sa_family=AF_INET, sin_addr=inet_addr("192.0.2.1")}, 16) = 1']
    assert linux_uat.outside("\n".join(quiet + loud)) == loud


def test_the_spec_leaves_the_windows_package_as_it_was():
    spec = (ROOT / "windows" / "ytax-paperwork.spec").read_text(encoding="utf-8")
    assert 'if LINUX else []' in spec and spec.count("LINUX") >= 4
    assert json.loads((ROOT / "linux" / "third-party-sources.json").read_text(encoding="utf-8"))["never"]
    done = subprocess.run([sys.executable, str(ROOT / "linux" / "build.py")], capture_output=True, text=True)
    assert done.returncode == 2 and "--out is required" in done.stderr
