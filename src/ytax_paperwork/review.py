# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""Private working-folder review plans. Choices are valid only for the original's exact bytes."""
from __future__ import annotations

import hashlib
import json
import secrets
import tempfile
from pathlib import Path

from . import redact
from .words import OcrDamaged

FILENAME = "PRIVATE-redaction-review.json"


class ReviewItemsOpen(redact.ReviewRequired):
    def __init__(self, count: int):
        self.count = count
        items = "1 review item still needs" if count == 1 else f"{count} review items still need"
        super().__init__(f"{items} a choice. In step 3, Find private information, "
                         "tick to hide or untick to leave visible. Mark any missing areas in the preview.")


def redaction_rules(folder: Path, *, allow_missing: bool = False) -> redact.Rules:
    path = folder / redact.RULES_NAME
    if not allow_missing:
        return redact.load_rules(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return redact.Rules([], [])
    rules = redact.parse_rules(data, require_configured=False, allow_empty=True)
    if rules and data.get("configured") is not True:
        raise ValueError("Edit the rules file, then set configured to true.")
    return rules


def rectangle(raw):
    if (not isinstance(raw, (list, tuple)) or len(raw) != 4
            or any(type(n) not in (float, int) or not 0 <= n <= 1 for n in raw)
            or raw[2] <= raw[0] or raw[3] <= raw[1]):
        raise ValueError("Draw a rectangle inside the page.")
    return tuple(raw)


def load(folder: Path) -> dict | None:
    try:
        data = json.loads((folder / FILENAME).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("files"), dict):
        raise ValueError("The review file could not be read.")
    files = data["files"]
    for name, entry in files.items():
        if (not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str)
                or not isinstance(entry.get("items"), list) or type(entry.get("pages")) is not int):
            raise ValueError("The review file has an invalid document.")
        if type(entry.get("confirmed_empty", False)) is not bool:
            raise ValueError("The review file has an invalid confirmation.")
        for item in entry["items"]:
            if (not isinstance(item, dict) or item.get("file") != name or not isinstance(item.get("id"), str)
                    or type(item.get("page")) is not int or not isinstance(item.get("boxes"), list)
                    or item.get("action") not in (None, "hide", "keep")):
                raise ValueError("The review file has an invalid item.")
            for box in item["boxes"]:
                rectangle(box)
    return files


def save(folder: Path, files: dict) -> None:
    # Retain the locations, decisions and random group IDs. Matched text stays in memory.
    recorded = {name: {**entry, "items": [{k: v for k, v in item.items() if k not in ("value", "label", "group_value")}
                                         for item in entry["items"]]} for name, entry in files.items()}
    target = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as out:
            target = Path(out.name)
            json.dump({"version": 1, "files": recorded}, out, ensure_ascii=True)
        target.replace(folder / FILENAME)
    finally:
        if target is not None:
            target.unlink(missing_ok=True)


def find(folder: Path, previous: dict, on_file, on_page, *, rules: redact.Rules | None = None) -> dict:
    from .detection import Finding, complete, read_document, repeats, terms_for

    if rules is None:
        rules = redaction_rules(folder, allow_missing=True)
    files = {}
    documents, terms = {}, {}
    sources = redact.originals(folder)
    for i, path in enumerate(sources):
        name = redact.original_name(folder, path)
        on_file(i, 2 * len(sources), name)
        try:
            if not path.resolve().is_relative_to((folder / redact.ORIGINALS).resolve()):
                raise ValueError("Original is outside the working folder")
            digest = redact._digest(path)
            pages = 0

            def progress(index, total):
                nonlocal pages
                pages = total
                on_page(index, total)

            fields, reading = read_document(path, progress)
            found = complete(fields, reading, rules=rules)
            if redact._digest(path) != digest:
                raise ValueError("Original changed during review")
        except (redact.Stopped, OcrDamaged):
            raise
        except Exception:
            # No finding can be trusted if this file failed or changed while reading.
            files[name] = {"sha256": "", "pages": 0, "items": [
                {**Finding(0, "Document", "", (), review=True, reason="The original could not be read").record(name, ""),
                 "action": None}]}
            continue
        documents[name] = (i, digest, pages, found, reading)
        terms.update(terms_for(found))
    permitted = {value: kind for value, kind in terms.items() if not rules.kept(value)}
    for name, (i, digest, pages, found, reading) in documents.items():
        on_file(len(sources) + i, 2 * len(sources), name)
        located = found + repeats(found, reading, permitted)
        items = [dict(item.record(name, digest), action="hide" if item.boxes else None) for item in located]
        old = previous.get(name, {})
        old_items = {item["id"]: item for item in old.get("items", [])} if old.get("sha256") == digest else {}
        # Reuse an earlier group's ID when any of its occurrences survives a new Find.
        group_ids = {(item["kind"], item["group_value"]): prior["group_id"] for item in items
                     if (prior := old_items.get(item["id"], {})).get("group_id")}
        confirmed_empty = False
        for item in items:
            if value := item.pop("group_value"):
                key = (item["kind"], value)
                if key not in group_ids:
                    group_ids[key] = secrets.token_hex(16)
                item["group_id"] = group_ids[key]
        if old.get("sha256") == digest:
            for item in items:
                if item["id"] in old_items:
                    decision = old_items[item["id"]]
                    item.update(action=decision["action"], boxes=decision["boxes"])
            items.extend(item for item in old_items.values() if item.get("manual"))
            confirmed_empty = old.get("confirmed_empty") is True and all(item["action"] == "keep" for item in items)
        files[name] = {"sha256": digest, "pages": pages, "items": items, "confirmed_empty": confirmed_empty}
    return files


def original(folder: Path, name: str) -> Path:
    root = (folder / redact.ORIGINALS).resolve()
    path = folder / redact.ORIGINALS / name
    if (not path.resolve().is_relative_to(root) or not path.is_file()
            or redact.original_name(folder, path) != name or path.suffix.lower() not in redact.SUFFIXES):
        raise ValueError("Choose a document in the originals folder.")
    return path


def checked_original(folder: Path, review: dict, name: str) -> Path:
    path = original(folder, name)
    if review.get(name, {}).get("sha256") != redact._digest(path):
        raise ValueError("The original changed or could not be read. Find private information again.")
    return path


def decide(files: dict, ids: list, action: str) -> None:
    if action not in ("hide", "keep", "reset") or not isinstance(ids, list) or not ids:
        raise ValueError("Choose at least one review item and an action.")
    items = [item for entry in files.values() for item in entry["items"] if item["id"] in ids]
    if len(items) != len(ids) or any(not files[item["file"]]["sha256"] for item in items):
        raise ValueError("Choose review items from documents that could be read.")
    for item in items:
        # Checking an item without an area requests a mark before a copy can be made.
        item["action"] = None if action == "reset" or (action == "hide" and not item["boxes"]) else action
        files[item["file"]]["confirmed_empty"] = False


def confirm_empty(entry: dict, confirmed: bool) -> None:
    if confirmed and any(item["action"] != "keep" for item in entry["items"]):
        raise ValueError("Resolve all review items as skipped before confirming that nothing needs redaction.")
    entry["confirmed_empty"] = confirmed


def mark(files: dict, name: str, page: int, box, finding_id: str | None) -> None:
    box = rectangle(box)
    items = files[name]["items"]
    if finding_id is not None:
        item = next((item for item in items if item["id"] == finding_id and item["page"] == page), None)
        if item is None:
            raise ValueError("Open the page for that review item.")
        item["boxes"], item["action"] = [box], "hide"
    else:
        items.append({"id": secrets.token_hex(16), "file": name, "page": page, "kind": "Manual redaction",
                      "boxes": [box], "review": False, "reason": "", "manual": True, "action": "hide"})
    files[name]["confirmed_empty"] = False


def regions(entry: dict, digest: str) -> dict:
    if not entry or entry.get("sha256") != digest:
        raise redact.ReviewRequired("Find private information again for this original before making a copy.")
    pending = sum(item["action"] not in {"keep", "hide"} for item in entry["items"])
    if pending:
        raise ReviewItemsOpen(pending)
    result = {}
    for item in entry["items"]:
        if item["action"] == "hide":
            page = item["page"]
            if type(page) is not int or page < 0 or not item["boxes"]:
                raise ValueError("The review file has an invalid page or area.")
            result.setdefault(page, []).extend(rectangle(box) for box in item["boxes"])
    return result


def fingerprint(entry: dict) -> str:
    selected = [(item["id"], item["page"], item["action"], item["boxes"]) for item in entry["items"]]
    return hashlib.sha256(json.dumps([entry["sha256"], selected, entry.get("confirmed_empty", False)]).encode()).hexdigest()


def rules_fingerprint(rules: redact.Rules) -> str:
    data = [rules.literals, rules.sources, rules.labels, rules.keep, rules.blackout_pictures]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()
