<!--
  Copyright (c) 2026 TRIPLE J AI LLC
  SPDX-License-Identifier: AGPL-3.0-only
  Contains original software from the ytax project.
  See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
-->

# ytax-paperwork

Paperwork is a standalone app that hides names, addresses and identification numbers in tax documents. It reads printed or scanned
PDFs and photos into Markdown that keeps each page's layout. Every printed
caption stays with the figure printed for it, so an AI assistant or another program can read the
figures without seeing who they belong to.

Everything runs on this computer, with no AI service. Nothing is sent anywhere.

## The page

```
ytax-paperwork                                   # no arguments: the page (as `ytax-paperwork page`)
ytax-paperwork page [--folder FOLDER] [--no-browser] [--port PORT]
ytax-paperwork-gui                               # the page with no console window
```

opens a page on this computer (127.0.0.1 only) for one working folder, its five steps as tabs.
Find, Make and Markdown
each run beside the page with a progress bar and Stop; nothing else can be started or changed
while one runs, and another step waits until it is done or stopped. `ytax-paperwork-gui` (on Windows `ytax-paperwork-gui.exe`) opens no console window: it ends
when **Close ytax-paperwork** is clicked on the page, or once no page has been open for 5 minutes with
nothing running. `ytax-paperwork` and `ytax-paperwork page` keep their console window, and end when it is
closed.

On Linux, unpack the package (`tar -xzf ytax-paperwork-<version>-linux-x64.tar.gz`) and, in its folder,
run `./ytax-paperwork-gui` for the page or `./ytax-paperwork --help` for the command line. It needs a
64-bit Intel or AMD computer and the GNU C library 2.31 or later (Debian 11, Ubuntu 20.04, Fedora 32 and
later), and installs nothing.

1. **The working folder.** Typed (its full path), or chosen with Browse… on Windows. ytax-paperwork adds its
   `originals` and `redacted` folders.
2. **Your originals** go in `originals/` and are never changed.
3. **Your rules** opens first under **What to hide**. Rules are kept in `pii-rules.json` and apply
   across documents. A folder with a review plan also applies the areas you marked to hide.
   If a reviewed file has no redactions, Paperwork holds the copy until you open its preview
   and choose **Confirm no redaction needed**.
   - **A string or a regular expression of your own**: enter a value and add it as a string
     (`literals`, hidden wherever it is printed, in any letter case) or a regular expression
     (`patterns`).
     **Suggest name variations** takes the given and family names separately and offers forms
     with initials and the family name first. Select the forms to add as strings.
   - **Labels** (`labels`): what is printed for a caption is hidden in every document, the lines
     under it down to the next caption, the text after it when it ends with a colon
     (`Name: Jordan Sample`), and a number printed beside it (`Account No. 1234-5678`); for a
     date of birth, the date nearest its caption in its column, above or below it (`04 12 1980`
     printed one part to a box over its caption is one date). The page lists the labels
     ytax-paperwork knows (Name, Address, Social security number, Identification number, Account
     number, Control number, Telephone, E-mail, Date of birth);
     any other is looked for as written. A caption that names the payer's side only (the payer,
     the employer, the partnership, the paid preparer's firm) is left alone, and so is a foreign
     address's country name. A caption followed by its instruction (`Home address (number and
     street). If you have a P.O. box, see instructions.`) is still a caption, and a ZIP code is
     taken under its own caption (`ZIP code`), never alone.
   - **Patterns** (`patterns`): regular expressions, each hiding every text of its shape. The page
     lists the common ones by name (a social security number, one with its first five hidden, an
     employer identification number, a telephone number that is not toll-free, an e-mail address,
     nine digits in a row, an account number with all but its end hidden).
   - Above the labels and above the patterns, **Select all** ticks every one of that list, or
     unticks them all; a label or pattern of your own stays either way.

   `pii-rules-sample.json` holds every label and pattern above and made-up strings: copy it into
   the working folder as `pii-rules.json`, edit it, and set `configured` to `true`.

   **Find private information** reads the originals' text and OCRs images on the same page.
   It looks for the strings, labels, and patterns in **Your rules**. The boxes start ticked.
   Untick an item to remove its review mark. Your rules still apply when making copies.
   Repeated text in one document appears in one row. Open **N places** to preview each
   location or change its choice. Use **Hide all shown** to change the displayed choices.
   For an open item, use **Preview** to mark the area or untick the item.

   Decisions are stored in `PRIVATE-redaction-review.json`, bound to the original file's checksum.
   Keep this file in the working folder. A document with unresolved items or changed source bytes
   is held until reviewed again. Copy names keep the original structure with hidden text removed.
   Open each finished copy before sharing it. After a change, make fresh copies and Markdown for sharing.

   **Suggest strings from your labels and patterns** lists matches from the labels and patterns you
   selected. Open **Preview** to see each match on its page, or tick and add the matches as strings.
   Use the top checkbox to tick or untick the list.
   - What your rules already hide shows ticked, and its own box unticks it; a name's other ways
     of being written are unticked with it. One of your strings is taken out of `literals`; one a
     label or pattern finds is kept printed (`keep`: the whole value, in any letter case, listed
     under your own rules as "Not hidden"). Ticked again, it is hidden again. The two tick boxes
     at the top and on each group leave these alone.
   - A group's "In your rules" is a tick box too: unticked, its label or pattern is taken out of
     the rules.
4. **The copies** go into `redacted/` — what may be given to an AI assistant — named after the
   original with any identifier in the name replaced by `REDACTED`. Every redacted copy is a PDF.
   - A text PDF is redacted in place: the text is removed, not covered.
   - A scan or a photo becomes a PDF of its pages as pictures, with each match painted out where
     ytax-paperwork's OCR reads it. Text OCR cannot read is not found, so look at a scan's copy most
     carefully.
   - A picture inside a text PDF (a logo, a signature, a scanned part) is read by OCR too: a match
     in it is painted black, a picture OCR reads no words in is taken out of the copy, and a
     picture whose words match nothing is kept and named for you to look at. Taking a picture out
     blanks it where it is drawn; MuPDF writes some (a 1-bit scanned signature, a corner mark)
     back blank but still drawn. Such a copy is kept, and each picture is named by its page, the
     part of the page, inches from the top left and its size, and whether it is one colour now
     (blank: nothing in it shows). With **Take out pictures OCR reads no words in, and black out
     where they were** ticked (`"blackout_unreadable_pictures": true` in `pii-rules.json`), each
     such picture's object is taken off the page and its place covered black, and a picture under
     or over it goes with it.
   - Each copy is read again after it is saved. Where a string of your own, what a label found,
     or a number shaped as an SSN, an ITIN or an EIN is still printed on a page, the copy is not
     written, and the page is named. Where another pattern or a regular expression of your own
     still matches, the copy is kept and the page names what is left, each match with its pages
     and its kind of rule: hide what is left before you share it. A string is always
     hidden whole. One printed against an amount on the line above or below keeps off it, so the
     amount stays printed; one printed over an amount on its own line takes the amount with it.
     The page names the pages where an amount went with a string, and where a picture with words
     in it was kept, to look at; what is blacked out is not listed again. Each string's pages are
     kept in the private report, never in the steps.
   - A rerun replaces only a copy ytax-paperwork wrote. After a run, each row of the table has a tick
     box under **Redact again**: **Redact the ticked files again** writes only those originals'
     copies again (with the rules and the setting as they are now), and leaves the others' copies
     and rows as they were. The private report,
     `PRIVATE-redaction-report.json`, sits in the working folder and names the originals: never
     share it. It is written after every file, so a run stopped part-way still knows each copy.
   - A fillable form's fields are made part of its pages first, so the rules find what they hold,
     and form data left behind with no field in it is taken off;
     a tagged PDF's accessibility tags (and the alternate texts they carry) are taken off.
   - **Copied over** unchanged, so `redacted/` holds it too: a PDF read whole by its text, and read
     again another way, in which no rule matches. Nothing in it is hidden, and the page says so:
     read it before you share it.
   - **Not copied**: a file ytax-paperwork cannot read or redact (encrypted, damaged, an XFA form,
     optional layers); a scan or a photo no rule matches in (OCR can miss a name); one in which a
     rule's text is still found after redaction where it cannot be seen on a page (in a picture or
     a scan's copy), or that another reading of the copy (a second PDF library, the page's drawing
     instructions) still finds.
5. **Markdown** of the redacted copies goes into `redacted-md/`, of the originals into
   `originals-md/`, or both in one run; the copies are ticked once there are any. Each keeps its
   place (`redacted/1099/bank.pdf` becomes `redacted-md/1099/bank.md`). `redacted-md/` is the text
   an AI assistant reads, a copied-over original included; an original with nothing in
   `redacted/` is named and never read into it. `originals-md/` is unredacted, to stay on this
   computer. Nothing is written into `redacted/` by this step. The step also holds a prompt, with
   a Copy button, for an AI assistant to write a copy's Markdown instead: given the redacted copy
   (never the original), it puts its transcription in a downloadable Markdown file, saved as that
   copy's `.md` in `redacted-md/`. Such a file
   carries no page mark, so a reader of it cannot take an empty box for a printed blank.

**The steps you take on the page** are kept in `ytax-paperwork-steps.jsonl` in the working folder, to
follow a problem back: which button, tab or tick by the page's own names, a row by its place, how
many characters were typed, and what each step did, counted (the files redacted, copied over or
not copied, with ytax-paperwork's reasons). Never a name, a number, a file name or anything typed.
**Save the steps for a report** at the end of the page writes them, with the version, into one
`ytax-paperwork-steps-report-<time>.json` in the working folder.

**The result is not a guarantee that nothing identifies you: read every copy before you share it.**

## The command line

The page's steps, each printing one JSON object on its standard output (`--progress`: a JSON
line per file before it):

```
ytax-paperwork find --folder FOLDER [--ocr auto|always|never]    # what to hide
ytax-paperwork find --folder FOLDER --occurrences                 # rule matches and page-relative rectangles
ytax-paperwork redact --folder FOLDER                          # the copies, from pii-rules.json
ytax-paperwork markdown --folder FOLDER [--from originals|both]  # the copies' Markdown, into redacted-md
ytax-paperwork transcribe --out FOLDER FILE...                 # FOLDER/<n>.md for each FILE
```

Markdown of any files or folders:

```
ytax-paperwork W-2.pdf 1099-INT.png --out transcribed/
ytax-paperwork originals                                       # into originals-md, subfolders kept
```

- `--ocr auto` (default): a page with a text layer is read from it; a page without one (a scan) is
  read by OCR. `--ocr always` reads every page by OCR; `--ocr never` only from the text layer.
- Images: PNG, JPEG, TIFF (every frame a page), BMP, WebP.

## What the Markdown looks like

One HTML comment per page (`<!-- page 1 of 2 · w-2.pdf · OCR · ytax-paperwork -->`), then each printed
row of the page as a one-row table whose cells are the page's boxes left to right, a box's lines
joined by `<br>`:

```
| 1 Wages, tips, other comp.<br>43,780.00 | 2 Federal income tax withheld<br>3,240.00 |
|---|---|
```

## Built with

The redaction: PyMuPDF 1.28 (AGPL-3.0). The OCR stack: RapidOCR 3.9 (PP-OCR models on ONNX
Runtime, shipped inside the package — nothing is downloaded), OpenCV, NumPy, Shapely, pdfplumber,
pypdfium2. Building and testing: `DEVELOPMENT.md`.

## License

ytax-paperwork's own code is licensed under the GNU Affero General Public License, version 3 only
(`AGPL-3.0-only`), with the ytax Supplemental Terms: [LICENSING.md](LICENSING.md),
[LICENSE](LICENSE), [legal/ADDITIONAL-TERMS.md](legal/ADDITIONAL-TERMS.md) and
[legal/NOTICE.md](legal/NOTICE.md). A separate commercial agreement for that code can be asked for:
[legal/COMMERCIAL-LICENSING.md](legal/COMMERCIAL-LICENSING.md). PyMuPDF and MuPDF stay under their
own AGPL terms, and every other dependency under its own license
([legal/COMPONENT-SCOPE.md](legal/COMPONENT-SCOPE.md)).

Source: <https://github.com/ytax-ai/ytax-paperwork>. Each package's own source, and the source
of MuPDF, PyMuPDF, GEOS and the other copyleft parts inside it, are offered beside the package;
[SOURCES.md](SOURCES.md) names each part and where its source is, and
[linux/SOURCES.md](linux/SOURCES.md) does the same for the Linux package. What changed in each release:
[CHANGELOG.md](CHANGELOG.md).
