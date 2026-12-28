# Copyright (c) 2026 TRIPLE J AI LLC
# SPDX-License-Identifier: AGPL-3.0-only
# Contains original software from the ytax project.
# See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
"""The page answers only the person who started it (page/own_person.py)."""
from __future__ import annotations

import http.client
import os
import socket
import sys
import threading

import pytest

from ytax_paperwork.page import own_person
from ytax_paperwork.page.server import make_server

LINUX = pytest.mark.skipif(not sys.platform.startswith("linux") or any(os.path.exists(p) for p in own_person._WSL),
                           reason="only Linux says whose a connection is")
CLIENT, SERVER = ("127.0.0.1", 0xAE78), ("127.0.0.1", 0x9B3D)
HEAD = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
ROW = "   1: {}:{} {}:{} {} 00000000:00000000 00:00000000 00000000 {:5d}        0 1\n"


def _table(tmp_path, user, state="01", inside_ipv6=False):
    ip = f"{int.from_bytes(bytes((127, 0, 0, 1)), sys.byteorder):08X}"
    if inside_ipv6:
        ip = "0" * 16 + f"{int.from_bytes(bytes((0, 0, 255, 255)), sys.byteorder):08X}" + ip
    table = tmp_path / "tcp"
    # the server's own end first: it is the reader's, whoever is at the other
    table.write_text(HEAD + ROW.format(ip, "9B3D", ip, "AE78", "01", os.getuid())
                     + ROW.format(ip, "AE78", ip, "9B3D", state, user))
    return [tmp_path / "none", table]


@LINUX
@pytest.mark.parametrize("inside_ipv6", (False, True))
def test_whose_a_connection_is(tmp_path, monkeypatch, inside_ipv6):
    monkeypatch.setattr(os, "getuid", lambda: 1000)
    def own(user, state="01"):
        return own_person.is_own_connection(CLIENT, SERVER, _table(tmp_path, user, state, inside_ipv6))
    assert own(1000) and own(1000, "04")
    assert not own(1001) and not own(65534)
    assert own(0)                       # the system itself
    assert not own(0, "04")             # closed by its program: whose it was is no longer said


@LINUX
def test_a_connection_not_listed_is_refused(tmp_path):
    assert not own_person.is_own_connection(CLIENT, SERVER, [tmp_path / "none"])
    assert not own_person.is_own_connection(("127.0.0.1", 5), SERVER, _table(tmp_path, os.getuid()))


@LINUX
@pytest.mark.parametrize("family, host", ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::ffff:127.0.0.1")))
def test_a_real_connection_of_ones_own(family, host):
    with socket.create_server(("127.0.0.1", 0)) as server, socket.socket(family) as client:
        client.connect((host, server.getsockname()[1]))
        accepted, address = server.accept()
        with accepted:
            assert own_person.is_own_connection(address, accepted.getsockname())


def test_an_error_refuses_the_connection_and_the_page_goes_on(tmp_path, monkeypatch):
    server, url, _ = make_server(tmp_path)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host, path = url.split("/", 3)[2:]
    def broken(client, server):
        raise ValueError("a table no one expected")
    whole = own_person.is_own_connection
    try:
        for check, status in ((broken, 403), (whole, 200)):
            monkeypatch.setattr(own_person, "is_own_connection", check)
            conn = http.client.HTTPConnection(host, timeout=20)
            conn.request("GET", "/" + path)
            assert conn.getresponse().status == status
            conn.close()
    finally:
        server.shutdown()
        server.server_close()


def test_elsewhere_nothing_is_asked(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert own_person.is_own_connection(CLIENT, SERVER, [])


def test_the_page_refuses_another_person_even_with_the_right_address(tmp_path, monkeypatch):
    server, url, _ = make_server(tmp_path)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host, path = url.split("/", 3)[2:]
    try:
        for own, status in ((True, 200), (False, 403)):
            monkeypatch.setattr(own_person, "is_own_connection", lambda client, server, own=own: own)
            conn = http.client.HTTPConnection(host, timeout=20)
            conn.request("GET", "/" + path)
            answer = conn.getresponse()
            assert answer.status == status
            assert (b"only the person who started it" in answer.read()) is not own
            conn.close()
    finally:
        server.shutdown()
        server.server_close()
