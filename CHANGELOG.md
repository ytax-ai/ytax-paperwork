<!--
  Copyright (c) 2026 TRIPLE J AI LLC
  SPDX-License-Identifier: AGPL-3.0-only
  Contains original software from the ytax project.
  See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
-->

# Changelog

Each release of ytax-paperwork, newest first. A modified version names here, or in a notice of its
own, how it differs from the ytax version it is based on (legal/ADDITIONAL-TERMS.md, section 2).

## 1.0.0rc2 — 2026-12-22

The second release candidate, built again before it was published (the build of 2026-12-21 was never
published). What changed since 1.0.0rc1:

- **Every zip of the release unpacks inside its own folder.** The source zip of tqdm, made from its
  files as installed in the build, held pip's launcher for its command (`../Scripts/tqdm.exe`): not
  tqdm's source, and its path climbed out of the folder the zip is unpacked into. A source zip made
  from the build's installed files now holds only what is inside the package's install folder, and
  the build stops if any zip it writes, the Windows package included, has an entry that is absolute
  or holds `..`.

- **Reading a scan sends nothing.** The OCR library (ONNX Runtime 1.30.0) reports to Microsoft unless
  it is told not to: an identifier for the computer, its processor, memory and system version, the
  full path of the program that runs (which can hold the account's name), the reading models' names
  and how long they ran. Neither the folder and file it was given nor the document's text was found
  in it. Seen on Linux; its maker documents macOS the same way, not tested here. Its switch,
  `ORT_DISABLE_TELEMETRY`, is now set before the library is loaded, whatever it was set to outside. On
  Windows the packaged program was watched while it read a scan, before and after this change: it
  made no outside connection.
- **A damaged installation says so, and connects to nothing.** RapidOCR, which holds the
  reading models, fetched one from the internet when its file was missing or had changed.
  ytax-paperwork now checks each before loading it, and says in plain words to install ytax-paperwork again.
- **Private information is reviewed with checkboxes.** What the rules and the suggestions find is
  listed by document and by where it stands on the page, a repeated finding grouped once by its
  document and text, each with a checkbox; the copy hides what is ticked, alongside the reviewed
  areas and the rules. Other ways a name can be written are offered to tick,
  guessed names that are not names are left out, a rule's suggestions can be previewed before
  they are kept, and saved review groups are kept between runs. Scanned PDFs are reviewed too, and
  the command line's list of places applies the folder's rules as well.
- A field is taken as a person's name by its caption (`Your name`, `Spouse's first name`,
  `Name of recipient`), not by a value that only looks like a name. The page lists a copy by its
  safe name.
- The measuring scripts and the Windows acceptance script run on their own, with no other program
  beside them; the OCR models' notice (PaddleOCR) ships with the package.
- Use the Paperwork name in Markdown page markers, the Python package, CLI, and Windows bundle.

## 1.0.0rc1 — 2026-12-04

The first release candidate, offered as its own download under the GNU Affero General Public
License, version 3 only, with the ytax Supplemental Terms version 1.0.

- **Redaction finds a name however it is printed.** A rule's text, and every pattern, is also
  looked for in the page read folded: a soft hyphen or a zero-width character inside a name, a
  name split with a hyphen over two lines that are separate text blocks, a ligature (`ﬁ`, `ﬂ`,
  `ﬃ`) on the page or in the rule, a full-width letter or a decomposed accent, a dash that is not
  `-` (an SSN printed with non-breaking hyphens), and a letter case a search does not fold
  (`ß`). Each place is removed from the copy's text, the hyphen or mark between its pieces too.
  A word broken over two lines is joined to the line below it in its column, whatever the file's
  order, over a page's end too; and a string of the rules broken with a hyphen is found by its
  pieces however the lines are laid out (far apart, in the next column, on the next page after
  its header, beside other text on the same line, in three pieces or out of reading order, a
  number at its own hyphen): each piece after the first starts a line, and only pieces that read
  as the string exactly are hidden. Curly apostrophes and quotation marks read as typed. The check
  after saving reads the copy the same way, and so do scans' OCR words (searched as written too,
  for a regular expression of one's own), file names and kept strings. A short word or number is
  still hidden only where it stands on its own.
- **The copy is read again another way.** After saving, the copy is read by a second PDF library
  (pdfium) and from its drawing instructions, each code read through its font's encoding and
  glyph names (a font's own `/Differences` too); what the rules find there refuses the copy,
  but for what the first reading names as left, at its own places only. A string of the rules,
  or a number shaped as an SSN, an ITIN or an EIN, still printed after redaction refuses the
  copy too. A document only that second reading finds something in is
  neither redacted nor copied over, and neither is a scan no rule matched in (OCR can miss a name).
- **A file name hides a name however its words are joined** (`Casey.Example`, `Example, Casey`):
  any mark between a string's letters, and a string's words in any order.
- **A copy's name is never a path.** It is made of letters, digits and a few marks only, never
  a separator, a drive's colon or a name Windows keeps for a device, and always lands in
  `redacted/`.
- **The release is complete in itself.** Beside the Windows package: the Paperwork source ZIP
  (its commit in `VERSION.json`), the source of MuPDF, PyMuPDF and GEOS, a source zip of the
  MPL-2.0 packages, `SOURCES.md` naming where the source of every other native part is, and
  `SHA256SUMS.txt`. Inside it: `LICENSE`, `LICENSING.md`, `legal/`, `SOURCES.md`,
  `NATIVE-LIBRARIES.txt` (every native file with its sha256) and this changelog. The build pins
  every package it installs (`windows/constraints.txt`), checks the versions it ships against
  `windows/third-party-sources.json`, stops on a native file no component names (a folder at a
  time), and builds only a clean checkout or an archive of a commit, naming that commit: from a
  checkout it exports the commit and builds that export, and the source zip, unpacked, builds
  itself (its `COMMIT`). The package goes into the release folder only once every source is
  there; one released with a source still pending names it in its `README.txt`.
- `scripts/release_check.py` checks a release's tree before it is offered or made public;
  `docs/PUBLIC-SNAPSHOT.md` says how the public repository is made from it.

Earlier builds were numbered `0.1.0.dev0`.
