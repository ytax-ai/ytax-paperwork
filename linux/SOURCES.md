<!--
  Copyright (c) 2026 TRIPLE J AI LLC
  SPDX-License-Identifier: AGPL-3.0-only
  Contains original software from the ytax project.
  See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
-->

# Where the source of each part of the Linux package is

Written by `python linux/build.py --sources-md` from `linux/third-party-sources.json`; `linux/build.py` checks that the package ships these versions and that every native file in it belongs to one of these parts (`NATIVE-LIBRARIES.txt` in the package names each, with its sha256).

ytax-paperwork's own source is `ytax-paperwork-<version>-linux-x64-source.zip`, beside the package, its commit in its `VERSION.json`; and <https://github.com/ytax-ai/ytax-paperwork>.

## Offered beside the package

Copyleft parts: their source is offered from the same place as the package, at no charge, for as long as the package is offered (AGPL-3.0 section 6(d); LGPL-2.1 section 4; MPL-2.0 section 3.2).

| Part | Version | License | In the package | Source beside the package | sha256 |
|---|---|---|---|---|---|
| MuPDF | 1.28.2 | AGPL-3.0-or-later | PyMuPDF 1.28.2 (pymupdf/libmupdf.so.28.2, libmupdfcpp.so.28.2) | `mupdf-1.28.2-source.tar.gz`, from https://mupdf.com/downloads/archive/mupdf-1.28.2-source.tar.gz (the archive PyMuPDF 1.28.2's setup.py builds from, its thirdparty/ libraries included) | `44075a84e329db55b9bef5f342a70fd26d69e48ad1d33cb89d9664581c641156` |
| PyMuPDF | 1.28.2 | AGPL-3.0-or-later | pymupdf/ (_mupdf.so, _extra.so, libmupdf.so.28.2, libmupdfcpp.so.28.2) | `pymupdf-1.28.2-source.tar.gz`, from https://pypi.org/project/PyMuPDF/1.28.2/ (its source distribution pymupdf-1.28.2.tar.gz, repacked with its files unchanged) | `5747b3907c213185e4cb9d9ad6e0ed415392ce017c3f7edc176b289d0c5e91bc` |
| GEOS | 3.14.1 | LGPL-2.1-or-later | Shapely 2.2.0 (shapely.libs/libgeos-*.so.3.14.1, libgeos_c-*.so.1.20.5), shared libraries that can be replaced | `geos-3.14.1.tar.bz2`, from https://download.osgeo.org/geos/geos-3.14.1.tar.bz2 | `3c20919cda9a505db07b5216baa980bacdaa0702da715b43f176fb07eff7e716` |
| certifi | 2026.10.23 | MPL-2.0 | certifi/ (Python, compiled into the program's archive; cacert.pem) | `certifi-2026.10.23-source.zip`, its files as installed in the build (https://pypi.org/project/certifi/2026.10.23/) | in SHA256SUMS-linux-x64.txt beside it |
| tqdm | 4.70.1 | MPL-2.0 AND MIT | tqdm/ (Python, compiled into the program's archive) | `tqdm-4.70.1-source.zip`, its files as installed in the build (https://pypi.org/project/tqdm/4.70.1/) | in SHA256SUMS-linux-x64.txt beside it |
| Eigen | commit 1d8b82b0740839c0de7f1242a3585e3390ff5f33, the one ONNX Runtime 1.30.0 builds with | MPL-2.0 | compiled into onnxruntime/capi (licenses/onnxruntime-1.30.0/onnxruntime/ThirdPartyNotices.txt) | `eigen-1d8b82b0740839c0de7f1242a3585e3390ff5f33.zip`, from https://github.com/eigen-mirror/eigen/archive/1d8b82b0740839c0de7f1242a3585e3390ff5f33/eigen-1d8b82b0740839c0de7f1242a3585e3390ff5f33.zip (the URL onnxruntime v1.30.0's cmake/deps.txt names; its SHA-1 matches the one pinned there, 05b19b49e6fbb91246be711d801160528c135e34) | `6a60d76351f97132669daeeb721d6bf14b008101883ad2d687a3201c5c461eb0` |

## Named here

Permissive parts: their exact source upstream.

| Part | Version | License | In the package | Source |
|---|---|---|---|---|
| PDFium | 7869 | BSD-3-Clause AND Apache-2.0 | pypdfium2 5.9.0 (pypdfium2_raw/libpdfium.so, the pdfium-binaries build of chromium/7869) | https://pdfium.googlesource.com/pdfium/+/refs/heads/chromium/7869 and https://github.com/bblanchon/pdfium-binaries/releases/tag/chromium%2F7869 |
| OpenCV | 5.1.0 | Apache-2.0; what is compiled into it permissive, each under its own license: libjpeg-turbo, libpng, libtiff, libwebp, OpenJPEG, zlib, HarfBuzz, Protocol Buffers, FlatBuffers, MLAS and others, and the Rubik font (OFL-1.1): THIRD-PARTY-NOTICES.txt names each and its text | cv2/cv2.abi3.so, built by linux/build.py from the source distribution of opencv-python 5.1.0.95 without FFmpeg, Qt, OpenBLAS and the other parts of its ready-made Linux wheel | https://pypi.org/project/opencv-python/5.1.0.95/ (opencv-python-5.1.0.95.tar.gz, sha256 3d4a901a458e9503c92610f237850cfc970c66b3f1cc94f45f2942715280ebab), which holds OpenCV 5.1.0 and its third-party sources |
| ONNX Runtime | 1.30.0 | MIT (Eigen, compiled into it, MPL-2.0: see Eigen) | onnxruntime 1.30.0 (onnxruntime/capi/*.so) | https://github.com/microsoft/onnxruntime/tree/v1.30.0 |
| Shapely | 2.2.0 | BSD-3-Clause | shapely/*.so | https://pypi.org/project/shapely/2.2.0/ |
| NumPy and OpenBLAS | 2.5.5 | BSD-3-Clause; OpenBLAS and LAPACK BSD-3-Clause; the GCC Fortran runtime in it GPL-3.0-or-later WITH GCC-exception-3.1 | numpy/**/*.so and numpy.libs/libscipy_openblas64_-*.so (OpenBLAS, with LAPACK and GCC's Fortran runtime compiled into it) | https://pypi.org/project/numpy/2.5.5/ and https://github.com/OpenMathLib/OpenBLAS |
| Pillow | 12.3.0 | MIT-CMU; its bundled image libraries under their own licenses (licenses/pillow-12.3.0/), all permissive: Zstandard by its BSD choice, liblzma 0BSD | PIL/*.so and pillow.libs/ (libjpeg-turbo, libtiff, OpenJPEG, libwebp, libavif with libaom, dav1d and libyuv in it, libxcb, libXau, liblzma, Zstandard); without its FreeType, Little CMS and Tk parts | https://pypi.org/project/pillow/12.3.0/ |
| Python and its extension modules | 3.13.16 | PSF-2.0; what is compiled into it permissive: Expat MIT, mpdecimal BSD-2-Clause and others (THIRD-PARTY-NOTICES.txt names each and its text) | libpython3.13.so.1.0 and the standard library's extension modules (python3.13/lib-dynload/); without ssl, hashlib's OpenSSL part, readline, curses, Tk, dbm and sqlite3 | https://www.python.org/ftp/python/3.13.16/Python-3.13.16.tar.xz (sha256 f4b1bfb3c79b5bb11b8d228a12504163b4c0dab4d679828d8f5f26b6cb6ab35d), built by linux/Containerfile |
| Other Python packages with compiled parts | as built | pyclipper MIT (Clipper BSL-1.0); PyYAML MIT; charset-normalizer MIT; cryptography Apache-2.0 OR BSD-3-Clause (OpenSSL 4.0, Apache-2.0, compiled into it); cffi MIT | pyclipper/, yaml/, charset_normalizer/, cryptography/, _cffi_backend | each package's page on PyPI, at the version in BUILD-ENVIRONMENT.txt |
| zlib | 1:1.2.11.dfsg-2+deb11u2 | Zlib | libz.so.1, from Debian 11's package zlib1g | https://sources.debian.org/src/zlib/1:1.2.11.dfsg-2+deb11u2/ |
| bzip2 | 1.0.8-4 | bzip2-1.0.6 (BSD-style) | libbz2.so.1.0, from Debian 11's package libbz2-1.0 | https://sources.debian.org/src/bzip2/1.0.8-4/ |
| liblzma | 5.2.5-2.1~deb11u1 | public domain | liblzma.so.5, from Debian 11's package liblzma5 | https://sources.debian.org/src/xz-utils/5.2.5-2.1~deb11u1/ |
| libffi | 3.3-6 | MIT | libffi.so.7, from Debian 11's package libffi7 | https://sources.debian.org/src/libffi/3.3-6/ |
| libuuid | 2.36.1-8+deb11u2 | BSD-3-Clause | libuuid.so.1, from Debian 11's package libuuid1 | https://sources.debian.org/src/util-linux/2.36.1-8+deb11u2/ |
| PyInstaller bootloader | 6.16.0 | GPL-2.0-or-later WITH Bootloader-exception | ytax-paperwork and ytax-paperwork-gui (the exception lets them be shipped with any program) | https://github.com/pyinstaller/pyinstaller/tree/v6.16.0/bootloader |

Never shipped: `*ffmpeg*`, `*libav[cfud]*`, `*libsw[sr]*`, `*libqt*`, `*libquadmath*`, `*libgfortran*`, `*libssl*`, `*libcrypto*`, `*libreadline*`, `*libgdbm*`, `*libstdc++*`, `*libgcc_s*`, `*libfreetype*`, `*libfribidi*`, `*_imagingft*`.
