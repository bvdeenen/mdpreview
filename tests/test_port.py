"""The port: a busy one moves on to a free one with fallback, and is an error without it."""

import errno
import socket
from http.server import BaseHTTPRequestHandler

import pytest

from mdpreview.server import bind


@pytest.fixture
def busy():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    yield s.getsockname()[1]
    s.close()


def test_a_busy_port_moves_on_to_a_free_one(busy):
    server = bind(busy, BaseHTTPRequestHandler, fallback=True)
    try:
        assert server.server_address[1] != busy
    finally:
        server.server_close()


def test_a_busy_port_without_fallback_is_an_error(busy):
    with pytest.raises(OSError) as e:
        bind(busy, BaseHTTPRequestHandler)
    assert e.value.errno == errno.EADDRINUSE
