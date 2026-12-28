# -*- mode: python ; coding: utf-8 -*-
# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
# PyInstaller spec for ytax-paperwork's one-folder package: the Windows one, run by windows/build.py,
# and the Linux one, run by linux/build.py (what differs there is under LINUX). Run in the build
# venv, where ytax-paperwork itself is installed (not editable), so its page files are package data.
#
# Two programs from one analysis over one shared `_internal\`: `ytax-paperwork.exe` (a console: the
# command line, and the page when given no arguments) and `ytax-paperwork-gui.exe` (no console window:
# the page, ending once it is closed).
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# The page: `page/server.py` reads `Path(__file__).parent` for index.html/app.js/app.css, which
# frozen is `_internal\ytax_paperwork\page\`, where package data lands.
_page_data = collect_data_files("ytax_paperwork")
# RapidOCR ships its PP-OCR ONNX models and its YAML settings INSIDE its package; PyInstaller has
# no hook for it, so they are collected here. Its `inference_engine` names engines it never runs
# (openvino, paddle, torch, tensorrt): not installed, so PyInstaller warns and drops them.
_rapidocr = collect_submodules("rapidocr")
_rapidocr_data = collect_data_files("rapidocr")
# numpy's private core is imported by name at runtime: collected whole, or OCR dies in the bundle
# on "No module named 'numpy._core._exceptions'".
_numpy = collect_submodules("numpy")

LINUX = sys.platform.startswith("linux")
# Left out of the Linux package, each for a library it would bring from the build's system that the
# program does not use: OpenSSL 1.1.1 (_ssl, _hashlib: Python's own hashing serves, and the program
# opens no outside connection), readline and gdbm (GPL), curses, Tk, SQLite.
# And the parts of Pillow that convert colour profiles and speak to Tk, which ytax-paperwork never uses.
_not_on_linux = ["_ssl", "_hashlib", "readline", "_curses", "_curses_panel", "curses", "_tkinter", "_dbm",
                 "_gdbm", "_sqlite3", "sqlite3", "PIL._imagingcms", "PIL._imagingtk"] if LINUX else []

a = Analysis(
    [os.path.join(SPECPATH, "ytax_paperwork_main.py")],
    pathex=[],
    binaries=[],
    datas=[*_page_data, *_rapidocr_data],
    hiddenimports=["ytax_paperwork.page.server", "ytax_paperwork.suggest", "ytax_paperwork.markdown",
                   "pdfplumber", "pypdfium2", "pymupdf", "rapidocr", "onnxruntime",
                   *_rapidocr, *_numpy],
    hookspath=[],
    runtime_hooks=[os.path.join(SPECPATH, os.pardir, "linux", "library_path.py")] if LINUX else [],
    excludes=["pytest", "tkinter", "torch", "paddle", "openvino", "tensorrt",
              "ctypes.macholib",         # for a Mac only
              "PIL._imagingft",          # draws text, which ytax-paperwork never does; has LGPL code in it
              *_not_on_linux],
    noarchive=False,
)
# OpenCV's FFmpeg video DLL arrives with cv2 and is loaded only when a video is opened, which
# ytax-paperwork never does: left out (29 MiB).
a.binaries = [b for b in a.binaries if "opencv_videoio_ffmpeg" not in b[0]]
if LINUX:
    # GCC's own runtime is every Linux system's: used from there, never shipped (linux/build.py, SYSTEM)
    a.binaries = [b for b in a.binaries if not os.path.basename(b[0]).startswith(("libstdc++.so", "libgcc_s.so"))]
pyz = PYZ(a.pure)

# UTF-8 mode, in the words PyInstaller's bootloader reads ("utf8_mode=1" is ignored): a `read_text()` without an encoding would otherwise use the Windows code page.
OPTIONS = [("X utf8=1", None, "OPTION")]

exe_console = EXE(pyz, a.scripts, OPTIONS, exclude_binaries=True, name="ytax-paperwork", console=True,
                  upx=False)
exe_gui = EXE(pyz, a.scripts, OPTIONS, exclude_binaries=True, name="ytax-paperwork-gui", console=False,
              disable_windowed_traceback=True, upx=False)
coll = COLLECT(exe_console, exe_gui, a.binaries, a.datas, strip=False, upx=False, name="ytax-paperwork")
