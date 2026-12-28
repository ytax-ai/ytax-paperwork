# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Run by the frozen Linux programs before their own code. PyInstaller starts them with
LD_LIBRARY_PATH naming the package's `_internal`, which every program they start would inherit: the
person's browser, opened for the page, would load this package's libraries in place of its own. The
variable is put back as it was; this program's own libraries are found all the same, since the
loader read it when the program started."""
import os

_before = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
if _before is None:
    os.environ.pop("LD_LIBRARY_PATH", None)
else:
    os.environ["LD_LIBRARY_PATH"] = _before
