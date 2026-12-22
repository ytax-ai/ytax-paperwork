# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""A folder a person typed or picked, as a folder on this machine (Windows, WSL or Linux)."""
from __future__ import annotations

import os
import re
from pathlib import Path


class FolderError(ValueError):
    """A folder this page cannot use, said in words a person can act on."""


_WINDOWS_PATH = re.compile(r"^([A-Za-z]):[\\/](.*)$", re.S)
_UNC_PREFIX = "\\\\"
# `\\wsl.localhost\<distro>\…` (or `\\wsl$\…`): how Windows names a folder inside WSL — what the
# Windows folder picker returns for one. Under WSL, for THIS distribution, it is that Linux folder.
_WSL_UNC = re.compile(r"^\\\\(?:wsl\.localhost|wsl\$)\\([^\\]+)\\?(.*)$", re.I | re.S)


def wsl_unc(path: Path) -> str | None:
    """A Linux folder as Windows names it from outside WSL, or None when this is not WSL."""
    distro = os.environ.get("WSL_DISTRO_NAME")
    if not distro or os.name == "nt":
        return None
    return f"\\\\wsl.localhost\\{distro}" + str(Path(path).resolve()).replace("/", "\\")


def resolve_folder(typed: str, home=None, windows=None) -> Path:
    """What a person typed, as a folder on THIS machine.

    Three shapes reach this page. A Linux path is itself. A name with no leading slash means the
    person's own home, never whatever directory this process happens to run in, which is the bug
    that put the repository's path in front of the folder. A Windows path is translated to its
    mount, because this server can run inside WSL while the person reads Windows paths off their
    own screen; if that drive is not mounted here it is refused by name, rather than glued onto the
    home folder, which is what was actually seen.

    ON WINDOWS ITSELF a Windows path IS the path and nothing is translated. Measured 2026-09-17 in
    the shipped bundle: `C:\\Users\\…` was refused there with "drive C: is not available here:
    nothing is mounted at /mnt/c" — WSL's answer, given to a person whose computer has no WSL and
    whose folder was right in front of them.
    """
    typed = (typed or "").strip().strip('"')
    if not typed:
        raise FolderError("Name a folder.")
    inside = _WSL_UNC.match(typed)
    if (inside and not (os.name == "nt" if windows is None else windows)
            and inside.group(1).lower() == (os.environ.get("WSL_DISTRO_NAME") or "").lower()):
        return Path("/" + inside.group(2).replace("\\", "/"))     # this WSL's own folder
    if typed.startswith(_UNC_PREFIX):
        raise FolderError("A network path like that cannot be reached from here. Give a folder on "
                          "this computer.")
    if os.name == "nt" if windows is None else windows:
        return Path(typed).expanduser()          # a Windows path on Windows is itself
    drive = _WINDOWS_PATH.match(typed)
    if drive:
        letter = drive.group(1).lower()
        rest = drive.group(2).replace("\\", "/")
        mount = Path("/mnt") / letter
        if not mount.is_dir() or not any(mount.iterdir()):
            raise FolderError(
                f"{typed} is a Windows folder, and drive {letter.upper()}: is not available here: "
                f"nothing is mounted at {mount}. Give a folder on this computer instead.")
        return mount / rest
    path = Path(typed).expanduser()
    if not path.is_absolute():
        path = Path(home or Path.home()) / path
    return path


def windows_form(path: Path) -> str | None:
    """`/mnt/c/Users/x` as `C:\\Users\\x` — how a person finds a WSL-mounted folder from the
    Windows side; None for a folder that is not on a mounted drive."""
    parts = Path(path).resolve().parts
    if len(parts) >= 3 and parts[0] == "/" and parts[1] == "mnt" and len(parts[2]) == 1:
        return parts[2].upper() + ":\\" + "\\".join(parts[3:])
    return None
