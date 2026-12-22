"""Controlled DNS/socket fixtures; no requests to third-party targets."""
import errno
import socket
import threading
import time

import pytest
from syncbox import provider_http


def test_all_address_attempts_share_one_connection_deadline(monkeypatch):
    clock = [0]
    attempts = []
    monkeypatch.setattr(provider_http.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(provider_http, '_addresses', lambda *a: [(socket.AF_INET, socket.SOCK_STREAM, 0, '', (f'93.184.216.{i}', 443)) for i in range(10)])
    class Socket:
        def settimeout(self, timeout):
            self.timeout = timeout
        def connect(self, address):
            attempts.append(address)
            clock[0] += self.timeout
            raise TimeoutError('fixture connection timed out')
        def close(self):
            pass
    monkeypatch.setattr(provider_http.socket, 'socket', lambda *a: Socket())
    with pytest.raises(TimeoutError):
        provider_http.public_connection(('example.com', 443), timeout=15)
    # Each address is capped so one dead address cannot starve the rest, but
    # all attempts together still never exceed the single deadline.
    assert len(attempts) == 15 // provider_http.CONNECT_ATTEMPT_TIMEOUT
    assert clock[0] == 15


def test_dead_ipv6_falls_back_to_ipv4_within_the_deadline(monkeypatch):
    clock = [0]
    attempts = []
    monkeypatch.setattr(provider_http.time, 'monotonic', lambda: clock[0])
    v6 = [(socket.AF_INET6, socket.SOCK_STREAM, 0, '', (f'2a04:4e42:{i}::810', 443, 0, 0)) for i in range(4)]
    v4 = [(socket.AF_INET, socket.SOCK_STREAM, 0, '', (f'151.101.{i}.42', 443)) for i in range(4)]
    monkeypatch.setattr(provider_http, '_addresses', lambda *a: v6 + v4)
    class Socket:
        def __init__(self, family):
            self.family = family
        def settimeout(self, timeout):
            self.timeout = timeout
        def connect(self, address):
            attempts.append(address[0])
            if self.family == socket.AF_INET6:
                clock[0] += self.timeout
                raise TimeoutError('fixture: no IPv6 route')
        def close(self):
            pass
    monkeypatch.setattr(provider_http.socket, 'socket', lambda family, *a: Socket(family))
    sock = provider_http.public_connection(('accounts.spotify.com', 443), timeout=15)
    assert sock.family == socket.AF_INET
    assert attempts == ['2a04:4e42:0::810', '151.101.0.42']
    assert clock[0] == provider_http.CONNECT_ATTEMPT_TIMEOUT


def test_unavailable_socket_family_falls_back_to_the_next_address(monkeypatch):
    candidates = [
        (socket.AF_INET6, socket.SOCK_STREAM, 0, "", ("2a04:4e42::810", 443, 0, 0)),
        (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("151.101.0.42", 443)),
    ]
    monkeypatch.setattr(provider_http, "_addresses", lambda *args: candidates)

    class Socket:
        def __init__(self, family, *args):
            if family == socket.AF_INET6:
                raise OSError(errno.EAFNOSUPPORT, "IPv6 unavailable")
            self.family = family

        def settimeout(self, timeout):
            self.timeout = timeout

        def connect(self, address):
            assert address == candidates[1][-1]

    monkeypatch.setattr(provider_http.socket, "socket", Socket)
    connected = provider_http.public_connection(("example.org", 443))
    assert connected.family == socket.AF_INET


def test_dns_wait_is_bounded_and_private_addresses_never_connect(monkeypatch):
    release = threading.Event()
    def resolve(*a, **kw):
        release.wait(1)
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('127.0.0.1', 443))]
    monkeypatch.setattr(provider_http.socket, 'getaddrinfo', resolve)
    before = time.monotonic()
    try:
        with pytest.raises(TimeoutError, match='provider_timeout'):
            provider_http.public_connection(('example.com', 443), timeout=.05)
        assert time.monotonic() - before < .5
    finally:
        release.set()
    monkeypatch.setattr(provider_http, '_addresses', lambda *a: resolve())
    monkeypatch.setattr(provider_http.socket, 'socket', lambda *a: pytest.fail('private address must not be fetched'))
    with pytest.raises(ValueError, match='private_network_destination'):
        provider_http.public_connection(('example.com', 443))


def test_no_answer_is_one_error_whatever_the_socket_said(monkeypatch):
    def offline(*args):
        raise socket.gaierror(8, 'nodename nor servname provided')
    monkeypatch.setattr(provider_http, '_addresses', offline)
    with pytest.raises(provider_http.Unreachable, match='nodename'):
        provider_http.request('https://api.deezer.com/track/1', hosts={'api.deezer.com'})
