# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""The page answers only the person who started it.

A page on 127.0.0.1 can be reached by everyone who uses the computer. Its address carries a secret, but
on Linux every user can read the command line a browser was started with, and the address is in it. So
there each connection is looked up in the system's own list of connections, which names the user whose
program made it."""
from __future__ import annotations

import os
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

_TABLES = ("/proc/net/tcp", "/proc/net/tcp6")
# WSL: the browser is a Windows program, whose connections are not a Linux user's
_WSL = ("/proc/sys/fs/binfmt_misc/WSLInterop", "/proc/sys/fs/binfmt_misc/WSLInterop-late")
_ESTABLISHED = "01"


def _ends(client: tuple, server: tuple) -> set:
    """The connection's two ends, seen from the client, as the tables write them: IPv4, and IPv4
    inside IPv6."""
    def end(address: tuple) -> str:
        number = int.from_bytes(bytes(int(part) for part in address[0].split(".")), sys.byteorder)
        return f"{number:08X}:{address[1]:04X}"
    a, b = end(client), end(server)
    inside = f"{0:016X}" + f"{int.from_bytes(bytes((0, 0, 255, 255)), sys.byteorder):08X}"
    return {(a, b), (inside + a, inside + b)}


def is_own_connection(client: tuple, server: tuple, tables=_TABLES) -> bool:
    """Whether the program at `client`, connected to this one at `server`, is run by the person who
    runs this one (or by the system itself, which can read everything anyway). True where a computer's
    other users cannot be told apart this way: on Windows, on macOS and under WSL. A connection the
    system does not list, or one already given up, is nobody's: False."""
    if not sys.platform.startswith("linux") or any(Path(p).exists() for p in _WSL):
        return True
    ends = _ends(client, server)
    for table in tables:
        try:
            lines = Path(table).read_text(encoding="ascii").splitlines()[1:]
        except (OSError, ValueError):
            continue
        for line in lines:
            field = line.split()
            if len(field) > 7 and (field[1], field[2]) in ends:
                user = int(field[7])
                # a socket its program has closed may be listed as the system's (0): only an open one counts
                return field[3] == _ESTABLISHED if user == 0 else user == os.getuid()
    return False


class OwnPersonServer(ThreadingHTTPServer):
    """A server on 127.0.0.1 that answers only the person who started it."""

    def verify_request(self, request, client_address) -> bool:
        try:
            own = is_own_connection(client_address, request.getsockname())
        except Exception:           # noqa: BLE001 — an error here would end the server: refused instead
            own = False
        if own:
            return True
        try:
            request.sendall(b"HTTP/1.0 403 Forbidden\r\nContent-Type: text/plain\r\n\r\n"
                            b"This page answers only the person who started it.\n")
        except OSError:
            pass
        return False
