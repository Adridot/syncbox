"""Small bounded HTTPS transport for catalogue metadata and provider share links."""

import errno
import http.client
import ipaddress
import re
import socket
import ssl
import time
import queue
import threading
from urllib.parse import urljoin, urlsplit

import certifi

# System DNS has no Python socket timeout. Limit both waiting and outstanding lookups.
_DNS_SLOTS = threading.BoundedSemaphore(2)


def _addresses(address, timeout):
    deadline = time.monotonic() + timeout
    if not _DNS_SLOTS.acquire(timeout=timeout):
        raise TimeoutError("provider_timeout")
    result = queue.Queue(maxsize=1)
    def resolve():
        try:
            result.put((socket.getaddrinfo(*address, type=socket.SOCK_STREAM), None))
        except Exception as error:
            result.put((None, error))
        finally:
            _DNS_SLOTS.release()
    threading.Thread(target=resolve, daemon=True, name="provider-dns").start()
    try:
        addresses, error = result.get(timeout=max(0, deadline - time.monotonic()))
    except queue.Empty:
        raise TimeoutError("provider_timeout") from None
    if error:
        raise error
    return addresses


def validate_url(url, hosts):
    try:
        parsed = urlsplit(url)
        if len(url) > 8192 or parsed.scheme != "https" or parsed.hostname not in hosts or parsed.port not in (None, 443) or parsed.username or parsed.password:
            raise ValueError()
        return parsed
    except (ValueError, TypeError):
        raise ValueError("unsupported_network_destination") from None


DEEZER_ARTWORK_HOST = ".dzcdn.net"
ARTWORK_HOSTS = (".scdn.co", ".spotifycdn.com", DEEZER_ARTWORK_HOST)


def artwork_url(value):
    """The address when it is a cover on a catalogue's own image host, or None.
    The interface loads it: nothing else may choose what it contacts."""
    try:
        parsed = urlsplit(value)
        if (
            len(value) <= 500
            and parsed.scheme == "https"
            and parsed.port in (None, 443)
            and not parsed.username
            # nothing but a plain name: a browser reads "evil.example\\.scdn.co"
            # as the host evil.example
            and re.fullmatch(r"[a-z0-9.-]+", parsed.hostname or "")
            and parsed.hostname.endswith(ARTWORK_HOSTS)
        ):
            return value
    except (AttributeError, TypeError, ValueError):
        pass
    return None


def is_deezer_artwork(value):
    """Older event rows only identify the artwork provider by its image host."""
    return bool(artwork_url(value) and urlsplit(value).hostname.endswith(DEEZER_ARTWORK_HOST))


def deezer_preview_url(value):
    if not isinstance(value, str) or not value.startswith("https://"):
        return None
    try:
        host = urlsplit(value).hostname
        if host and host.endswith((".dzcdn.net", ".deezer.com")) and re.fullmatch(r"[a-z0-9.-]+", host):
            validate_url(value, {host})
            return value
    except ValueError:
        pass
    return None


# Per-address connect budget. A network with broken IPv6 resolves AAAA first;
# without a cap the first dead address eats the whole deadline and the working
# IPv4 address is never tried (browsers survive this via Happy Eyeballs).
CONNECT_ATTEMPT_TIMEOUT = 3


def _interleave_families(addresses):
    """RFC 8305 section 4 ordering: alternate address families, keep resolver order."""
    by_family = {}
    for entry in addresses:
        by_family.setdefault(entry[0], []).append(entry)
    queues = list(by_family.values())
    ordered = []
    while any(queues):
        for family_queue in queues:
            if family_queue:
                ordered.append(family_queue.pop(0))
    return ordered


def public_connection(address, timeout=15, source_address=None):
    last_error = None
    deadline = time.monotonic() + timeout
    candidates = _interleave_families(_addresses(address, timeout))
    for index, (family, kind, proto, _, sockaddr) in enumerate(candidates):
        ip = ipaddress.ip_address(sockaddr[0])
        if not ip.is_global or (ip.version == 6 and ip.ipv4_mapped and not ip.ipv4_mapped.is_global):
            raise ValueError("private_network_destination")
        if time.monotonic() >= deadline:
            raise TimeoutError("provider_timeout")
        try:
            sock = socket.socket(family, kind, proto)
        except OSError as error:
            # DNS can return a family that this machine cannot open.
            if error.errno not in (errno.EAFNOSUPPORT, errno.EPROTONOSUPPORT):
                raise
            last_error = error
            continue
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("provider_timeout")
            last_candidate = index == len(candidates) - 1
            sock.settimeout(remaining if last_candidate else min(remaining, CONNECT_ATTEMPT_TIMEOUT))
            sock.connect(sockaddr)
            sock.settimeout(max(.001, deadline - time.monotonic()))
            return sock
        except OSError as error:
            last_error = error
            sock.close()
    raise last_error or OSError("provider_address_unavailable")


class Unreachable(OSError):
    """Nobody answered: offline, DNS failure, refused or timed-out connection."""


def request(url, **options):
    try:
        return _request(url, **options)
    except OSError as error:
        raise Unreachable(str(error)) from error


def _request(url, *, hosts, headers=None, data=None, method="GET", headers_only=False, max_bytes=4 * 1024 * 1024, timeout=15):
    deadline = time.monotonic() + 30
    origin = urlsplit(url).hostname
    for _ in range(6):
        parsed = validate_url(url, hosts)
        if headers and any(key.lower() == "authorization" for key in headers) and parsed.hostname != origin:
            raise ValueError("credential_redirect_refused")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("provider_timeout")
        conn = http.client.HTTPSConnection(parsed.hostname, timeout=min(timeout, remaining), context=ssl.create_default_context(cafile=certifi.where()))
        conn._create_connection = public_connection
        try:
            conn.request(method, parsed.path + ("?" + parsed.query if parsed.query else ""), body=data,
                         headers={**(headers or {}), "Accept-Encoding": "identity"})
            transport_socket = getattr(conn, "sock", None)
            if transport_socket:
                transport_socket.settimeout(max(.001, deadline - time.monotonic()))
            response = conn.getresponse()
            response_headers = dict(response.getheaders())
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location")
                if not location:
                    raise ValueError("invalid_provider_redirect")
                url = urljoin(url, location)
                if method != "GET":
                    raise ValueError("provider_post_redirect_refused")
                continue
            if headers_only:
                return response.status, response_headers, b"", url
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise ValueError("compressed_network_response_refused")
            chunks, size = [], 0
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError("provider_timeout")
                if transport_socket:
                    transport_socket.settimeout(max(.001, min(timeout, deadline - time.monotonic())))
                chunk = response.read1(min(65536, max_bytes + 1 - size))
                size += len(chunk)
                if size > max_bytes:
                    raise ValueError("network_byte_limit")
                if not chunk:
                    return response.status, response_headers, b"".join(chunks), url
                chunks.append(chunk)
        finally:
            conn.close()
    raise ValueError("provider_redirect_limit")
