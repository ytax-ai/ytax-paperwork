# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""The frozen programs' entry: `ytax-paperwork-gui.exe` (no console window) opens the page and ends once
it is closed; `ytax-paperwork.exe` (a console) is the command line, and with no arguments the page."""
import os
import sys
from pathlib import Path

os.environ["ORT_DISABLE_TELEMETRY"] = "1"    # before any import: see ytax_paperwork/__init__.py

from ytax_paperwork import cli  # noqa: E402

if __name__ == "__main__":
    if Path(sys.executable).stem.lower().endswith("-gui"):
        sys.exit(cli.gui())
    sys.exit(cli.main())
