<!--
  Copyright (c) 2026 TRIPLE J AI LLC
  SPDX-License-Identifier: AGPL-3.0-only
  Contains original software from the ytax project.
  See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
-->

# The public source repository

The public repository, `github.com/ytax-ai/ytax-paperwork`, is made from a clean tree, never from
this repository's history: the history keeps development-record wording and files the release
leaves out, and it is not rewritten. Each public commit is the tree `git archive` makes of a
release tag, so the public repository holds exactly the source a release offers.

The private release kit prepares and checks the candidate before the licensor approves it.
Only the release account publishes an approved candidate.

## The first release

1. Build the Windows package from the merged release commit and run the Windows acceptance
   tests against the resulting ZIP. Tag that commit in the private source repository as
   `v1.0.0rc1`. Both ZIPs name the tagged commit in `VERSION.json`.
2. Prepare the candidate with `tools/paperwork_release.py prepare` in the release kit. Give it the
   private checkout and tag, the complete Windows release directory, and the acceptance report.
   It exports the tag with `git archive`, runs this repository's release check and the kit's AGPL
   checks, and records the hashes of the snapshot, assets, and acceptance report.
3. Run the source tests from a separate copy of the export if needed:

   ```
   mkdir ../ytax-paperwork-public
   git archive --format=tar v1.0.0rc1 | tar -x -C ../ytax-paperwork-public
   ```

   ```
   cd ../ytax-paperwork-public
   python -m venv .venv && .venv/bin/python -m pip install -e . pytest
   .venv/bin/python -m pytest
   ```

4. Review the candidate and record the licensor's approval against its exact plan hash. The kit's
   promotion step verifies that approval and compares the public commit's exported tree to the
   private tag. It creates the public tag `1.0.0rc1` and, when run by the release account for
   publication, attaches the checked ZIPs, sources, and checksums.

## Later releases

Each release adds one commit to the public repository: the tree of its tag in this repository,
exported and checked as above, copied over the public checkout's files (a file the release no
longer holds is removed), committed with the version as its message and tagged. The public
history is then one commit per release, and `CHANGELOG.md` says what changed in each (the
modified-version notice of the supplemental terms, section 2).

## What is never in it

What `scripts/release_check.py` refuses: development-record wording, an issue's or a decision's
number, another program of the project named, a script importing it, an identifier's shape that
is not provably made up, a document file or a working file of the program, and an original file
without its license notice. Synthetic documents only, as everywhere in this repository.
