<!--
  Copyright (c) 2026 TRIPLE J AI LLC
  SPDX-License-Identifier: AGPL-3.0-only
  Contains original software from the ytax project.
  See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
-->

# Where the source of each part of the Windows package is

Written by `python windows/build.py --sources-md` from `windows/third-party-sources.json`; `windows/build.py` checks that the package ships these versions and that every native file in it belongs to one of these parts (`NATIVE-LIBRARIES.txt` in the package names each, with its sha256).

ytax-paperwork's own source is `ytax-paperwork-<version>-source.zip`, beside the package, its commit in its `VERSION.json`; and <https://github.com/ytax-ai/ytax-paperwork>.

## Offered beside the package

Copyleft parts: their source is offered from the same place as the package, at no charge, for as long as the package is offered (AGPL-3.0 section 6(d); LGPL-2.1 section 4; MPL-2.0 section 3.2).

| Part | Version | License | In the package | Source beside the package | sha256 |
|---|---|---|---|---|---|
| MuPDF | 1.28.2 | AGPL-3.0-or-later | PyMuPDF 1.28.2, statically linked into pymupdf/mupdfcpp64.dll | `mupdf-1.28.2-source.tar.gz`, from https://mupdf.com/downloads/archive/mupdf-1.28.2-source.tar.gz (the archive PyMuPDF 1.28.2's setup.py builds from, its thirdparty/ libraries included) | `44075a84e329db55b9bef5f342a70fd26d69e48ad1d33cb89d9664581c641156` |
| PyMuPDF | 1.28.2 | AGPL-3.0-or-later | pymupdf/ (_mupdf.pyd, _extra.pyd, mupdfcpp64.dll) | `pymupdf-1.28.2-source.tar.gz`, from https://pypi.org/project/PyMuPDF/1.28.2/ (its source distribution pymupdf-1.28.2.tar.gz, repacked with its files unchanged) | `5747b3907c213185e4cb9d9ad6e0ed415392ce017c3f7edc176b289d0c5e91bc` |
| GEOS | 3.14.1 | LGPL-2.1-or-later | Shapely 2.2.0 (Shapely.libs/geos-*.dll, geos_c-*.dll) | `geos-3.14.1.tar.bz2`, from https://download.osgeo.org/geos/geos-3.14.1.tar.bz2 | `3c20919cda9a505db07b5216baa980bacdaa0702da715b43f176fb07eff7e716` |
| certifi | 2026.10.23 | MPL-2.0 | certifi/ (Python, compiled into the program's archive; cacert.pem) | `certifi-2026.10.23-source.zip`, its files as installed in the build (https://pypi.org/project/certifi/2026.10.23/) | in SHA256SUMS.txt beside it |
| tqdm | 4.70.1 | MPL-2.0 AND MIT | tqdm/ (Python, compiled into the program's archive) | `tqdm-4.70.1-source.zip`, its files as installed in the build (https://pypi.org/project/tqdm/4.70.1/) | in SHA256SUMS.txt beside it |
| Eigen | commit 1d8b82b0740839c0de7f1242a3585e3390ff5f33, the one ONNX Runtime 1.30.0 builds with | MPL-2.0 | compiled into onnxruntime/capi/onnxruntime.dll (licenses/onnxruntime-1.30.0/onnxruntime/ThirdPartyNotices.txt) | `eigen-1d8b82b0740839c0de7f1242a3585e3390ff5f33.zip`, from https://github.com/eigen-mirror/eigen/archive/1d8b82b0740839c0de7f1242a3585e3390ff5f33/eigen-1d8b82b0740839c0de7f1242a3585e3390ff5f33.zip (the URL onnxruntime v1.30.0's cmake/deps.txt names; its SHA-1 matches the one pinned there, 05b19b49e6fbb91246be711d801160528c135e34) | `6a60d76351f97132669daeeb721d6bf14b008101883ad2d687a3201c5c461eb0` |

## Named here

Permissive parts: their exact source upstream.

| Part | Version | License | In the package | Source |
|---|---|---|---|---|
| PDFium | 7869 | BSD-3-Clause AND Apache-2.0 | pypdfium2 5.9.0 (pypdfium2_raw/pdfium.dll, the pdfium-binaries build of chromium/7869) | https://pdfium.googlesource.com/pdfium/+/refs/heads/chromium/7869 and https://github.com/bblanchon/pdfium-binaries/releases/tag/chromium%2F7869 |
| OpenCV | 5.1.0 | Apache-2.0 | opencv-python 5.1.0.95 (cv2/cv2.pyd; its own third-party libraries are listed in licenses/opencv-python-5.1.0.95/); the FFmpeg plugin is left out of the package | https://github.com/opencv/opencv/tree/5.1.0 built by https://github.com/opencv/opencv-python/tree/95 (PyPI source distribution opencv-python-5.1.0.95.tar.gz) |
| ONNX Runtime | 1.30.0 | MIT (Eigen, compiled into it, MPL-2.0: see Eigen) | onnxruntime 1.30.0 (onnxruntime/capi/*.dll, *.pyd), built from commit f2c39fe | https://github.com/microsoft/onnxruntime/tree/v1.30.0 |
| Shapely | 2.2.0 | BSD-3-Clause | shapely/*.pyd | https://pypi.org/project/shapely/2.2.0/ |
| NumPy and OpenBLAS | 2.5.5 | BSD-3-Clause; OpenBLAS BSD-3-Clause; its GCC runtime GPL-3.0-or-later WITH GCC-exception-3.1 | numpy/*.pyd and numpy.libs/ (scipy-openblas 0.3.34.237.2) | https://pypi.org/project/numpy/2.5.5/ and https://github.com/OpenMathLib/OpenBLAS |
| Pillow | 12.3.0 | MIT-CMU; its bundled image libraries under their own licenses (licenses/pillow-12.3.0/): FreeType under its FreeType License (of FTL or GPL-2.0, the permissive choice), liblzma 0BSD, the rest permissive | PIL/*.pyd | https://pypi.org/project/pillow/12.3.0/ |
| Other Python packages with compiled parts | as built | pyclipper MIT (Clipper BSL-1.0); PyYAML MIT; charset-normalizer MIT; cryptography Apache-2.0 OR BSD-3-Clause; cffi MIT | pyclipper/, yaml/, charset_normalizer/, cryptography/, _cffi_backend | each package's page on PyPI, at the version in BUILD-ENVIRONMENT.txt |
| Python and its extension modules | as built | PSF-2.0; OpenSSL Apache-2.0; libffi MIT | python3*.dll, the standard library's .pyd files, libcrypto-3.dll, libssl-3.dll, libffi-8.dll | https://www.python.org/downloads/source/ |
| PyInstaller bootloader | 6.16.0 | GPL-2.0-or-later WITH Bootloader-exception | ytax-paperwork.exe and ytax-paperwork-gui.exe (the exception lets them be shipped with any program) | https://github.com/pyinstaller/pyinstaller/tree/v6.16.0/bootloader |
| Microsoft Visual C++ runtime | as built | Microsoft Visual C++ Redistributable terms | msvcp140*.dll, vcruntime140*.dll, api-ms-win-*.dll, ucrtbase.dll | not open source; redistributable with the programs that use it |

Never shipped: `*ffmpeg*`.
