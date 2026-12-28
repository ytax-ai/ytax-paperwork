# -*- mode: python ; coding: utf-8 -*-
# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
# PyInstaller spec for ytax-paperwork's one-folder Windows package. Run by windows/build.py, in its
# build venv, where ytax-paperwork itself is installed (not editable), so its page files are package data.
#
# Two programs from one analysis over one shared `_internal\`: `ytax-paperwork.exe` (a console: the
# command line, and the page when given no arguments) and `ytax-paperwork-gui.exe` (no console window:
# the page, ending once it is closed).
import os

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

a = Analysis(
    [os.path.join(SPECPATH, "ytax_paperwork_main.py")],
    pathex=[],
    binaries=[],
    datas=[*_page_data, *_rapidocr_data],
    hiddenimports=["ytax_paperwork.page.server", "ytax_paperwork.suggest", "ytax_paperwork.markdown",
                   "pdfplumber", "pypdfium2", "pymupdf", "rapidocr", "onnxruntime",
                   *_rapidocr, *_numpy],
    hookspath=[],
    runtime_hooks=[],
    excludes=["pytest", "tkinter", "torch", "paddle", "openvino", "tensorrt"],
    noarchive=False,
)
# OpenCV's FFmpeg video DLL arrives with cv2 and is loaded only when a video is opened, which
# ytax-paperwork never does: left out (29 MiB).
a.binaries = [b for b in a.binaries if "opencv_videoio_ffmpeg" not in b[0]]
pyz = PYZ(a.pure)

# UTF-8 mode, in the words PyInstaller's bootloader reads ("utf8_mode=1" is ignored): a `read_text()` without an encoding would otherwise use the Windows code page.
OPTIONS = [("X utf8=1", None, "OPTION")]

exe_console = EXE(pyz, a.scripts, OPTIONS, exclude_binaries=True, name="ytax-paperwork", console=True,
                  upx=False)
exe_gui = EXE(pyz, a.scripts, OPTIONS, exclude_binaries=True, name="ytax-paperwork-gui", console=False,
              disable_windowed_traceback=True, upx=False)
coll = COLLECT(exe_console, exe_gui, a.binaries, a.datas, strip=False, upx=False, name="ytax-paperwork")
