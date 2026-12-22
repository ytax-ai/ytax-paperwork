# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""A folder typed or picked, as a folder on this machine, and the Windows folder picker reached from
here. No window opens: the picker's PowerShell is never started."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from ytax_paperwork.page import folder_picker
from ytax_paperwork.page.folders import FolderError, resolve_folder, windows_form, wsl_unc

# A Linux or WSL folder (`/srv/taxes`, `/mnt/c/...`) is another path on Windows itself, where
# `/srv` is `C:\srv`: those shapes are tested where they can reach this program.
posix_only = pytest.mark.skipif(os.name == "nt", reason="a Linux path is another path on Windows")


@posix_only
def test_a_typed_folder_is_a_folder_on_this_machine(tmp_path, monkeypatch):
    monkeypatch.setenv("WSL_DISTRO_NAME", "Sample")
    assert resolve_folder("  \"/srv/taxes\" ", windows=False) == Path("/srv/taxes")
    assert resolve_folder("taxes/2025", home=tmp_path, windows=False) == tmp_path / "taxes/2025"
    assert resolve_folder(r"\\wsl.localhost\Sample\home\casey\taxes", windows=False) == Path("/home/casey/taxes")
    for typed, said in (("", "Name a folder"), (r"\\server\share\taxes", "network path"),
                        (r"\\wsl$\Other\home", "network path")):
        with pytest.raises(FolderError, match=said):
            resolve_folder(typed, windows=False)


def test_a_windows_folder_on_windows_is_itself():
    assert resolve_folder(r"C:\Users\casey\taxes", windows=True) == Path(r"C:\Users\casey\taxes")
    with pytest.raises(FolderError, match="network path"):
        resolve_folder(r"\\server\share\taxes", windows=True)


@posix_only
def test_a_windows_folder_under_wsl_is_its_mount_or_refused_by_name(tmp_path, monkeypatch):
    real = Path.is_dir
    mounted = tmp_path / "mnt-c"
    (mounted / "Users").mkdir(parents=True)
    monkeypatch.setattr(Path, "is_dir", lambda self: True if str(self) in ("/mnt/c", "/mnt/q") else real(self))
    monkeypatch.setattr(Path, "iterdir", lambda self: iter([mounted / "Users"] if str(self) == "/mnt/c" else []))
    assert resolve_folder(r"C:\Users\casey\taxes", windows=False) == Path("/mnt/c/Users/casey/taxes")
    with pytest.raises(FolderError, match=r"drive Q: is not available here"):
        resolve_folder(r"Q:\taxes", windows=False)


@posix_only
def test_how_windows_names_a_folder_from_outside(monkeypatch):
    assert windows_form(Path("/mnt/c/Users/casey")) == r"C:\Users\casey"
    assert windows_form(Path("/srv/taxes")) is None
    monkeypatch.setenv("WSL_DISTRO_NAME", "Sample")
    monkeypatch.setattr(folder_picker.os, "name", "posix")
    assert wsl_unc(Path("/srv/taxes")) == r"\\wsl.localhost\Sample\srv\taxes"
    monkeypatch.delenv("WSL_DISTRO_NAME")
    assert wsl_unc(Path("/srv/taxes")) is None


def test_the_picker_opens_only_where_powershell_can_be_reached(tmp_path, monkeypatch):
    monkeypatch.setattr(folder_picker.os, "name", "nt")
    assert folder_picker._command("")[0] == folder_picker.POWERSHELL
    monkeypatch.setattr(folder_picker.os, "name", "posix")
    monkeypatch.delenv("YTAX_WINDOWS_PYTHON", raising=False)
    assert folder_picker._command("") is None
    with pytest.raises(folder_picker.PickerUnavailable, match="no Windows folder picker"):
        folder_picker.pick_folder("")
    # under WSL: a Windows Python named for it starts PowerShell on the Windows side
    python = tmp_path / "python.exe"
    python.write_bytes(b"")
    real = Path.exists
    monkeypatch.setattr(Path, "exists", lambda self: True if "WSLInterop" in str(self) else real(self))
    monkeypatch.setenv("YTAX_WINDOWS_PYTHON", str(python))
    command = folder_picker._command("")
    assert command[0] == str(python) and command[-1] == folder_picker._SCRIPT
    monkeypatch.setattr(folder_picker.sys, "platform", "linux")
    assert folder_picker.child_window() == {}
    monkeypatch.setattr(folder_picker.sys, "platform", "win32")
    assert "creationflags" in folder_picker.child_window()


def test_the_picker_returns_the_folder_or_says_why_not(monkeypatch):
    monkeypatch.setattr(folder_picker, "_command", lambda start: ["powershell"])
    monkeypatch.setattr(folder_picker.os, "name", "posix")
    seen = {}

    def ran(returncode=0, stdout="", stderr=""):
        def run(command, env, **kw):
            seen.update(env)
            return subprocess.CompletedProcess(command, returncode, stdout, stderr)
        monkeypatch.setattr(folder_picker.subprocess, "run", run)

    ran(stdout="C:\\Users\\casey\\taxes\r\n")
    assert folder_picker.pick_folder(r"C:\Users") == r"C:\Users\casey\taxes"
    assert seen["YTAX_PICK_START"] == r"C:\Users" and "YTAX_PICK_TITLE" in seen["WSLENV"]
    ran(stdout="")
    assert folder_picker.pick_folder("") is None                  # cancelled
    ran(returncode=1, stderr="first\nAccess is denied.")
    with pytest.raises(folder_picker.PickerUnavailable, match="Access is denied"):
        folder_picker.pick_folder("")
    ran(returncode=1)
    with pytest.raises(folder_picker.PickerUnavailable, match="no reason given"):
        folder_picker.pick_folder("")

    def timed_out(command, **kw):
        raise subprocess.TimeoutExpired(command, 900)
    monkeypatch.setattr(folder_picker.subprocess, "run", timed_out)
    with pytest.raises(folder_picker.PickerUnavailable, match="could not be opened"):
        folder_picker.pick_folder("")


def test_on_windows_the_picker_needs_no_wsl_passage(monkeypatch):
    monkeypatch.setattr(folder_picker, "_command", lambda start: ["powershell"])
    monkeypatch.setattr(folder_picker.os, "name", "nt")
    seen = {}

    def run(command, env, **kw):
        seen.update(env)
        return subprocess.CompletedProcess(command, 0, "C:\\taxes\r\n", "")
    monkeypatch.setenv("WSLENV", "")
    monkeypatch.setattr(folder_picker.subprocess, "run", run)
    assert folder_picker.pick_folder("") == "C:\\taxes" and seen["WSLENV"] == ""
