# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""The rules ytax-paperwork knows by name: the shapes and the captions Find more to hide looks for, which
a person may also put into `pii-rules.json` whole.

- A PATTERN hides every text of its shape, wherever it is printed: its regular expression goes
  into the rules' `patterns` as written here, so the page can name it.
- A LABEL hides what is printed for a caption: the lines under it in its own column (down to the
  next caption), the text after it on its own line when it ends with a colon (`Name: …`), and a
  number or an e-mail address printed beside it (`Account No. 1234-5678`).
  The rules' `labels` hold the label's name; a name not listed here is looked for as written, in
  any letter case. A caption that names the payer's side only (the payer, the employer, the
  partnership…) is left alone: those are a business's, not the person's.

Never an amount, a date or a ZIP code alone (a ZIP code only under its own caption): a rule for
those removes figures the return needs.
"""
from __future__ import annotations

import re

PATTERNS = (
    {"id": "ssn", "name": "Social security number", "example": "123-45-6789",
     "regex": r"(?<![\dA-Za-z])\d{3}-\d{2}-\d{4}(?![\dA-Za-z])", "find": True},
    {"id": "ssn-masked", "name": "Social security number with its first five hidden",
     "example": "XXX-XX-6789", "regex": r"(?<![\w*])(?:[Xx*]{3}-[Xx*]{2}-|\*{5})\d{4}(?!\d)", "find": True},
    {"id": "ein", "name": "Employer identification number", "example": "12-3456789",
     "regex": r"(?<![\dA-Za-z-])\d{2}-\d{7}(?![\dA-Za-z])", "find": True},
    # a toll-free number is a business's, never a person's
    {"id": "telephone", "name": "Telephone number, not a toll-free one", "example": "(555) 010-0199",
     "regex": r"(?<!\d)(?!\(?8(?:00|33|44|55|66|77|88)\b)(?:\(\d{3}\)\s?|\d{3}[-.\s])\d{3}[-.]\d{4}(?!\d)",
     "find": True},
    {"id": "email", "name": "E-mail address", "example": "jordan@example.com",
     "regex": r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "find": True},
    {"id": "nine-digits", "name": "Nine digits in a row (a number above, written without dashes)",
     "example": "123456789", "regex": r"(?<![\w,.-])\d{9}(?![\w,.-])", "find": False},
    {"id": "masked-account", "name": "Account number with all but its end hidden",
     "example": "*****4321", "regex": r"(?<![\w*])(?:[Xx*]{3,}|[Xx*]{2,}-)\s?\d{3,}(?:[ -]\d+)*(?![\w*])",
     "find": False},
)

LABELS = (
    {"id": "name", "name": "Name", "regex": r"\bname\b"},
    {"id": "address", "name": "Address", "regex": r"address|city,? (?:or )?town|zip code"},
    {"id": "ssn", "name": "Social security number", "regex": r"social security|\bSSN\b"},
    {"id": "id-number", "name": "Identification number",
     "regex": r"identification (number|no)|\b(TIN|EIN|ITIN)\b|state ID|ID (number|no)"},
    {"id": "account", "name": "Account number", "regex": r"account (number|no)"},
    {"id": "control", "name": "Control number", "regex": r"control (number|no)"},
    {"id": "telephone", "name": "Telephone", "regex": r"telephone|phone"},
    {"id": "email", "name": "E-mail", "regex": r"e-?mail"},
    {"id": "birth-date", "name": "Date of birth", "regex": r"date of birth|birth ?date|\bDOB\b"},
)

# every caption Find more to hide looks under
ANY_LABEL = re.compile("|".join(f"(?:{lab['regex']})" for lab in LABELS), re.IGNORECASE)
FIND_SHAPES = tuple(p for p in PATTERNS if p["find"])


def label(name: str) -> dict:
    """A label by its name in the rules: the library's (any letter case), or one of the person's
    own, looked for as written."""
    for lab in LABELS:
        if lab["name"].casefold() == name.strip().casefold():
            return dict(lab, compiled=re.compile(lab["regex"], re.IGNORECASE))
    words = name.split()
    regex = r"(?<!\w)" + r"\s+".join(re.escape(w) for w in words) + r"(?!\w)"
    return {"id": "own:" + " ".join(words).casefold(), "name": " ".join(words), "regex": regex,
            "compiled": re.compile(regex, re.IGNORECASE)}


def label_of(caption: str) -> dict | None:
    """The first library label a printed caption names."""
    return next((lab for lab in LABELS if re.search(lab["regex"], caption, re.IGNORECASE)), None)
