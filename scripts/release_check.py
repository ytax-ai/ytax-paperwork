# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Check a source tree before it is released or made public: what the public snapshot holds.

    python scripts/release_check.py                 # the tree `git archive HEAD` makes (.gitattributes applied)
    python scripts/release_check.py --ref v1.0.0rc1 # the tree of a tag
    python scripts/release_check.py --tree DIR      # a tree already exported

It fails (exit 1, each finding on a line: file, line, what) on:

- development-record wording: who asked for a change, a directive's or a decision's number, an
  issue or pull request's number, another program of the project or the private repository named,
  a path on a development machine (a person's own folder too, but a made-up user's,
  `SYNTHETIC_USERS`);
- a script importing another program of the project;
- an identifier's shape, on a line read with any dash as `-` and what prints nothing dropped: a
  social security number (dashed or spaced) or nine digits that could be one or an ITIN, an
  employer identification number that could be one, a telephone number, an e-mail address.
  Synthetic values pass only by shape (an SSN area SSA never issues: 000, 666; a group of 00 or a
  serial of 0000; 9xx, never an SSN, with a group no ITIN has; an EIN prefix the IRS never
  assigns; a telephone number with no area code or exchange a person has; an e-mail at a reserved
  example domain or one of the project's two addresses) or by exact value in ALLOWED, each with its
  reason;
- a document file (a PDF, a picture, a spreadsheet) or a working file of the program (rules,
  reports, the steps record): a real person's data could be in it;
- an original file without the license notice (the SPDX line and the attribution), and a missing
  license document.

Never prints a matched value beyond the line it is on; never reads anything outside the tree.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# the words are written so that this file does not match itself
WORDING = [
    (re.compile(r"\boper[a]tors?\b", re.IGNORECASE), "names who asked for a change"),
    (re.compile(r"\bdirect[i]ves?\s*\d+", re.IGNORECASE), "a directive's number"),
    (re.compile(r"\bdecisi[o]n\s*\d+|\bD-\d{3}\b", re.IGNORECASE), "a decision's number"),
    (re.compile(r"(?:\b(?:issue|PR|pull request|addresses|fixes|closes)\s*#\d+|\(#\d+\)"
                r"|\b(?:issue|PR|pull request)s?\s+\d+\b|\bGH-\d+|\b(?:pull|issues)/\d+)", re.IGNORECASE),
     "an issue's or a pull request's number"),
    (re.compile(r"dragon[t]ax|ytax[-_ ]pr[e]p|D-Yu-[A]ssociates", re.IGNORECASE),
     "another program of the project, or the private repository"),
    (re.compile(r"/mnt/sh[a]re|\bWSLSh[a]re\b", re.IGNORECASE), "a development machine's path"),
]
# a person's own folder on a machine: `/home/<user>`, `/Users/<user>`, `C:\Users\<user>`
HOME = re.compile(r"(?:/h[o]me/|/Us[e]rs/|\b[A-Za-z]:\\+Us[e]rs\\+)([^/\\\s`'\")]+)", re.IGNORECASE)
# the made-up users the tests and the documents write such a folder with
SYNTHETIC_USERS = {"casey", "jordan", "x", "…", "...", "you", "user", "<user>", "<you>", "<x>"}
# a bare number after a hash sign (an issue or a pull request), outside a style sheet's colours
BARE_NUMBER = re.compile(r"(?<![\w&#])#\d{1,5}\b")
IMPORT = re.compile(r"^\s*(?:from|import)\s+ytax_pr[e]p\b", re.MULTILINE)

# the shapes, on a line read with any dash as `-` and what prints nothing dropped (`_plain`)
# (beside a letter too, `SSN` and its digits run on, but never inside a hexadecimal digest)
SSN = re.compile(r"(?<![0-9A-Fa-f])(\d{3})([- ])(\d{2})\2(\d{4})(?![0-9A-Fa-f])")
# nine digits: at a sentence's end, before a comma or a dash too; never inside a longer number, an
# amount or a digest
NINE = re.compile(r"(?<![0-9A-Fa-f/])(?<!\d[.,])(\d{9})(?![0-9A-Fa-f/]|[.,]\d)")
EIN = re.compile(r"(?<![0-9A-Fa-f-])(\d{2})[- ](\d{7})(?![0-9A-Fa-f])")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<![\w-])\(?(\d{3})\)?[-. ]?(\d{3})[-. ](\d{4})(?![\w-])|(?<![\w.,-])(\d{3})(\d{3})(\d{4})(?![\w.,-])")
# any dash as `-`; a character that prints nothing (a soft hyphen, a zero-width space) dropped
_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2212\ufe63\uff0d"), "-")
_UNSEEN = re.compile("[\u00ad\u200b-\u200f\u2060-\u2064\ufeff]")
# an ITIN's groups (IRS): a 9xx number with one of them is an ITIN's shape, not a made-up value
ITIN_GROUPS = {*range(50, 66), *range(70, 89), *range(90, 93), *range(94, 100)}
# telephone numbers no person has: an area code or an exchange starting 0 or 1 (none is), a
# toll-free area code (a business's), or 555-0100 to 555-0199 (set aside for fiction)
PHONE_NONE = re.compile(r"^[01]|^8(00|33|44|55|66|77|88)$")
# prefixes the IRS has never assigned to an EIN
EIN_NEVER = {"00", "07", "08", "09", "17", "18", "19", "28", "29", "49", "69", "70", "78", "79", "89", "96", "97"}
OWN_EMAILS = {"license@ytax.ai", "info@ytax.ai"}
RESERVED_DOMAINS = re.compile(r"@(?:[\w-]+\.)*example(?:\.(?:com|org|net))?$", re.IGNORECASE)
# made-up values in the shapes above that are not provably invalid, by exact value
ALLOWED = {
    "123-45-6789": "the SSN every guide uses as an example; never issued",
    "123456789": "the same digits run together",
    "987-65-4321": "in the ten numbers SSA set aside for advertisements (its last four 4320 to 4329)",
    "987654321": "the same digits run together",
    "12-3456789": "the EIN shape's example in the IRS's own instructions",
    "001234567": "the made-up EIN 00-1234567 (a prefix never assigned) run together",
    "900280013": "the made-up SSN 900-28-0013 (9xx, a group no ITIN has) run together; the sample rules' value",
    "900112222": "the made-up SSN 900-11-2222 (9xx, a group no ITIN has) run together",
}

DOCUMENTS = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".heic", ".gif",
             ".xlsx", ".xls", ".csv", ".docx", ".doc", ".zip", ".7z", ".tar", ".gz"}
WORKING = re.compile(r"(^|/)(pii-rules\.json|PRIVATE-[^/]*|ytax-(?:intake|paperwork)-steps[^/]*|\.env)$")
NOTICE = ("SPDX-License-Identifier: AGPL-3.0-only", "Contains original software from the ytax project.",
          "Copyright (c) 2026 TRIPLE J AI LLC")
# files that carry no notice of their own: the license documents (copied unchanged), JSON (no
# comments), third-party texts
NO_NOTICE = re.compile(r"^(LICENSE|LICENSING\.md|legal/.*|windows/licenses/.*|.*\.json|\.gitattributes)$")
NEEDS_NOTICE = re.compile(r"\.(py|js|css|html|md|spec|toml|txt|cfg|ini|sh|ps1)$|^\.gitignore$")
LICENSE_DOCS = ["LICENSE", "LICENSING.md", "legal/ADDITIONAL-TERMS.md", "legal/COMMERCIAL-LICENSING.md",
                "legal/COMPONENT-SCOPE.md", "legal/NOTICE.md"]
# the GNU AGPL-3.0 text, unchanged (https://www.gnu.org/licenses/agpl-3.0.txt): its own words
# (section 13, on who runs a network server) are the license's, not the project's
AGPL_SHA256 = "0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0"
# an archive's tree is checked whole; only a checkout's own machinery is not part of it
SKIP_DIRS = {".git"}


def _ssn_invalid(area: str, group: str, serial: str) -> bool:
    """Never an SSN and never an ITIN: an area SSA never issues (000, 666), a group of 00 or a
    serial of 0000, or an area of 9xx (never an SSN) whose group is none of an ITIN's."""
    return (area in ("000", "666") or group == "00" or serial == "0000"
            or (area[0] == "9" and int(group) not in ITIN_GROUPS))


def _plain(line: str) -> str:
    return _UNSEEN.sub("", line).translate(_DASHES)


def identifiers(line: str) -> list[str]:
    """The identifier shapes on `line` (read as `_plain` gives it) that are not provably made up."""
    line = _plain(line)
    found = []
    for m in SSN.finditer(line):
        area, _, group, serial = m.groups()
        if not _ssn_invalid(area, group, serial) and m.group(0).replace(" ", "-") not in ALLOWED:
            found.append("a social security number's shape")
    for m in NINE.finditer(line):
        d = m.group(1)
        # neither an SSN or an ITIN, nor an EIN run together
        if not (_ssn_invalid(d[:3], d[3:5], d[5:]) and d[:2] in EIN_NEVER) and d not in ALLOWED:
            found.append("nine digits that could be an SSN or an EIN")
    for m in EIN.finditer(line):
        if m.group(1) not in EIN_NEVER and m.group(0).replace(" ", "-") not in ALLOWED:
            found.append("an employer identification number's shape")
    for m in PHONE.finditer(line):
        area, exchange, number = m.group(1, 2, 3) if m.group(1) else m.group(4, 5, 6)
        fiction = exchange == "555" and number.startswith("01")
        if not (PHONE_NONE.search(area) or PHONE_NONE.search(exchange) or fiction) and m.group(0) not in ALLOWED:
            found.append("a telephone number's shape")
    for m in EMAIL.finditer(line):
        address = m.group(0).rstrip(".").lower()
        if address not in OWN_EMAILS and not RESERVED_DOMAINS.search(address):
            found.append("an e-mail address")
    return found


def files_of(tree: Path) -> list[Path]:
    return sorted(p for p in tree.rglob("*") if p.is_file()
                  and not any(part in SKIP_DIRS for part in p.relative_to(tree).parts))


def check_tree(tree: Path) -> list[str]:
    """Every finding in `tree`, as `file:line: what`."""
    out = []
    names = {p.relative_to(tree).as_posix(): p for p in files_of(tree)}
    for doc in LICENSE_DOCS:
        if doc not in names:
            out.append(f"{doc}: missing (a license document every release carries)")
    for rel, path in names.items():
        if path.suffix.lower() in DOCUMENTS:
            out.append(f"{rel}: a document file (a real person's data could be in it)")
            continue
        if WORKING.search(rel):
            out.append(f"{rel}: a working file of the program (rules, a report or the steps record)")
            continue
        raw = path.read_bytes()
        if b"\0" in raw[:4096]:
            out.append(f"{rel}: a binary file")
            continue
        text = raw.decode("utf-8", errors="replace")
        if rel == "LICENSE":
            if hashlib.sha256(raw).hexdigest() != AGPL_SHA256:
                out.append("LICENSE: not the GNU AGPL-3.0 text unchanged")
            continue
        if NEEDS_NOTICE.search(rel) and not NO_NOTICE.match(rel):
            head = "\n".join(text.splitlines()[:12])
            if not all(n in head for n in NOTICE):
                out.append(f"{rel}: no license notice (the SPDX line, the copyright and the attribution) at its top")
        if rel.endswith(".py") and IMPORT.search(text):
            out.append(f"{rel}: imports another program of the project")
        for n, line in enumerate(text.splitlines(), 1):
            for pattern, what in WORDING:
                if pattern.search(line):
                    out.append(f"{rel}:{n}: {what}")
            if any(m.group(1).lower() not in SYNTHETIC_USERS for m in HOME.finditer(line)):
                out.append(f"{rel}:{n}: a development machine's path")
            if not rel.endswith(".css") and BARE_NUMBER.search(line) and not any(p.search(line) for p, _ in WORDING[3:4]):
                out.append(f"{rel}:{n}: an issue's or a pull request's number")
            for what in identifiers(line):
                if what == "an e-mail address" and rel.startswith("windows/licenses/"):
                    continue                    # an author's, in a third-party license text copied unchanged
                out.append(f"{rel}:{n}: {what}")
    return out


def export(ref: str, into: Path, repo: Path = ROOT) -> Path:
    """`git archive <ref>` of `repo`, unpacked into `into`: what a release or the snapshot holds."""
    tar = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", ref], capture_output=True, check=True)
    with tarfile.open(fileobj=io.BytesIO(tar.stdout)) as t:
        t.extractall(into, filter="data")
    return into


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tree", type=Path, help="a tree already exported (default: git archive of --ref)")
    ap.add_argument("--ref", default="HEAD", help="the commit or tag to export (default HEAD)")
    args = ap.parse_args(argv)
    with tempfile.TemporaryDirectory() as tmp:
        tree = args.tree.resolve() if args.tree else export(args.ref, Path(tmp))
        found = check_tree(tree)
        checked = len(files_of(tree))
    for line in found:
        print(line)
    print(f"release check: {checked} files, {len(found)} findings", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
