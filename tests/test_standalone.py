# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""ytax-paperwork ships on its own: what it ships names no other program of the project."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = [p for p in (ROOT / "src" / "ytax_paperwork").rglob("*") if p.is_file() and "__pycache__" not in p.parts]
SHIPPED += [ROOT / "README.md", ROOT / "pyproject.toml", ROOT / "pii-rules-sample.json",
            ROOT / "CHANGELOG.md", ROOT / "SOURCES.md", ROOT / "DEVELOPMENT.md"]
LEGAL = [ROOT / "LICENSE", ROOT / "LICENSING.md", *sorted((ROOT / "legal").glob("*.md"))]
SHIPPED += LEGAL[1:]   # LICENSE is the GNU text, unchanged: its own words (the person who runs a network server)
SHIPPED += [p for p in (ROOT / "windows").rglob("*") if p.is_file() and "__pycache__" not in p.parts]  # in the source zip
NAMES = re.compile(
    r"ytax[-_ ](?:pr[e]p|f[a]cts|factb[o]ok|int[a]ke|r[e]ad)|dragon[t]ax",
    re.IGNORECASE,
)
LEGACY_LOG = '_LEGACY_STEPS = "ytax-' + 'intake-steps.jsonl"'
NOTICE = "SPDX-License-Identifier: AGPL-3.0-only"


def test_the_license_ships_and_every_source_file_says_so():
    """AGPL-3.0-only with the supplemental terms: the documents at the root, the notice in each file,
    the package metadata, and the page saying where the license and the source are."""
    assert [p.name for p in LEGAL] == ["LICENSE", "LICENSING.md", "ADDITIONAL-TERMS.md",
                                       "COMMERCIAL-LICENSING.md", "COMPONENT-SCOPE.md", "NOTICE.md"]
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in LEGAL[0].read_text(encoding="utf-8")
    sources = [p for d in ("src", "tests", "scripts", "windows") for p in (ROOT / d).rglob("*")
               if p.suffix in (".py", ".js", ".css", ".html", ".spec") and "__pycache__" not in p.parts]
    assert [str(p.relative_to(ROOT)) for p in sources if NOTICE not in p.read_text(encoding="utf-8")] == []
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'license = "AGPL-3.0-only"' in project and '"legal/*.md"' in project
    page = (ROOT / "src" / "ytax_paperwork" / "page" / "index.html").read_text(encoding="utf-8")
    assert "GNU Affero General Public" in page and "github.com/ytax-ai/ytax-paperwork" in page


def test_nothing_shipped_names_another_program():
    found = [f"{p.relative_to(ROOT)}:{n}" for p in SHIPPED if p.is_file()
             for n, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1)
             if (NAMES.search(line) or re.search(r"\boper[a]tor\b", line, re.IGNORECASE))
             and (p.relative_to(ROOT).as_posix(), line) !=
             ("src/ytax_paperwork/page/steps.py", LEGACY_LOG)]
    assert found == []


def test_development_tools_are_standalone():
    development = [ROOT / "CLAUDE.md", ROOT / "docs" / "MEASURING.md"]
    development += [p for p in (ROOT / "scripts").glob("*.py")]
    assert not [
        str(p.relative_to(ROOT)) for p in development
        if p.is_file() and NAMES.search(p.read_text(encoding="utf-8"))
    ]
