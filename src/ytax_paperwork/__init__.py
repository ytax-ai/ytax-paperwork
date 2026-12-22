# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""ytax-paperwork: scanned or printed tax documents -> identifiers hidden, and layout-keeping Markdown."""
import os

# The OCR runtime (onnxruntime) reports to its maker unless this is set before it is first loaded: an
# identifier for the computer, what computer it is, the reading models, and this program's full path
# (a person's account name can be in it; what the program was started with was not). Seen on Linux
# 2026-12-21; its maker documents macOS the same way, not tested here. Set, not defaulted, so a "0"
# the program was started with does not turn it on.
os.environ["ORT_DISABLE_TELEMETRY"] = "1"

__version__ = "1.0.0rc2"
