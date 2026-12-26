from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

import httpcore
import httpx

CONNECT_TIMEOUT = 8.0
READ_TIMEOUT = 20.0
TOTAL_TIMEOUT = 30.0
MAX_BYTES = 4_000_000
METADATA_NAMES = frozenset({
    'metadata.google.internal', 'metadata.goog', 'metadata',
    'instance-data', 'instance-data.ec2.internal',
})
INTERNAL_SUFFIXES = ('.internal', '.local', '.localhost', '.home.arpa', '.lan', '.intranet', '.corp')
METADATA_ADDRESSES = frozenset({'169.254.169.254', '100.100.100.200', '192.0.0.192',
                                'fd00:ec2::254'})


class UnsafeDestination(ValueError):
    pass


def _reason_for_ip(ip: ipaddress._BaseAddress) -> str | None:
    if str(ip) in METADATA_ADDRESSES:
        return 'cloud metadata address'
    if isinstance(ip, ipaddress.IPv6Address):
        for embedded in (ip.ipv4_mapped, ip.sixtofour, getattr(ip, 'teredo', None) and ip.teredo[1]):
            if embedded is not None:
                inner = _reason_for_ip(embedded)
                if inner:
                    return f'IPv6-embedded {inner}'
        if ip.is_site_local:
            return 'site-local address'
    if ip.is_loopback:
        return 'loopback address'
    if ip.is_link_local:
        return 'link-local address'
    if ip.is_private:
        return 'private address'
    if ip.is_multicast:
        return 'multicast address'
    if ip.is_reserved:
        return 'reserved address'
    if ip.is_unspecified:
        return 'unspecified address'
    if not ip.is_global:
        return 'non-public address'
    return None


def check_address(value) -> ipaddress._BaseAddress:
    try:
        ip = ipaddress.ip_address(str(value))
    except ValueError:
        raise UnsafeDestination(f'not an IP address: {value!r}') from None
    reason = _reason_for_ip(ip)
    if reason:
        raise UnsafeDestination(f'{value} is a {reason}')
    return ip


def check_host_name(host: str) -> str:
    host = (host or '').strip().rstrip('.').lower()
    if not host or len(host) > 253:
        raise UnsafeDestination('store host is missing or too long')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        check_address(host)
        return host
    if host in METADATA_NAMES or any(host.endswith(s) for s in INTERNAL_SUFFIXES):
        return _refuse(host, 'an internal host name')
    if '.' not in host:
        return _refuse(host, 'a single-label host name, which cannot be a public store')
    labels = host.split('.')
    for label in labels:
        if not label or len(label) > 63 or label.startswith('-') or label.endswith('-'):
            return _refuse(host, 'a malformed host name')
        if not all(ch.isalnum() or ch == '-' for ch in label):
            return _refuse(host, 'a malformed host name')
    if labels[-1].isdigit():
        return _refuse(host, 'a malformed host name')
    return host


def _refuse(host: str, what: str):
    raise UnsafeDestination(f'{host} is {what}')


def normalise_origin(raw) -> dict:
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 512:
        raise UnsafeDestination('store address is missing or too long')
    text = raw.strip()
    if '://' not in text:
        text = 'https://' + text
    parts = urlsplit(text)
    if parts.scheme != 'https':
        raise UnsafeDestination('the store address must use https')
    if parts.username or parts.password or '@' in (parts.netloc or ''):
        raise UnsafeDestination('the store address must not carry credentials')
    if parts.fragment or parts.query:
        raise UnsafeDestination('the store address must not carry a query or fragment')
    if parts.path not in ('', '/'):
        raise UnsafeDestination('give the store address only, with no path')
    try:
        host, port = parts.hostname, parts.port
    except ValueError:
        raise UnsafeDestination('the store address has a malformed port') from None
    host = check_host_name(host or '')
    if port is not None and not (1 <= port <= 65535):
        raise UnsafeDestination('the store address has a malformed port')
    if port in (None, 443):
        origin, port = 'https://' + host, 443
    else:
        origin = f'https://{host}:{port}'
    return {'origin': origin, 'host': host, 'port': port,
            'account_ref': host if port == 443 else f'{host}:{port}'}


def resolve_public(host: str, port: int = 443) -> str:
    host = check_host_name(host)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return host
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise UnsafeDestination(f'{host} does not resolve') from exc
    except OSError as exc:
        raise UnsafeDestination(f'{host} could not be resolved') from exc
    addresses = []
    for family, _type, _proto, _canon, sockaddr in infos:
        if family not in (socket.AF_INET, socket.AF_INET6):
            raise UnsafeDestination(f'{host} resolves to an address family we cannot check')
        check_address(sockaddr[0])
        addresses.append(sockaddr[0])
    if not addresses:
        raise UnsafeDestination(f'{host} does not resolve')
    return addresses[0]


class GuardedBackend(httpcore.SyncBackend):
    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        address = resolve_public(host, port)
        return super().connect_tcp(address, port, timeout=timeout, local_address=local_address,
                                   socket_options=socket_options)


def guarded_transport() -> httpx.HTTPTransport:
    transport = httpx.HTTPTransport(verify=True, trust_env=False, retries=0)
    transport._pool = httpcore.ConnectionPool(
        ssl_context=httpx.create_ssl_context(verify=True, trust_env=False),
        max_connections=4, keepalive_expiry=5.0, retries=0,
        network_backend=GuardedBackend())
    return transport


def read_capped(response: "httpx.Response", limit: int | None = None) -> bytes:
    limit = MAX_BYTES if limit is None else limit
    chunks, total = [], 0
    for chunk in response.iter_bytes():
        total += len(chunk)
        if total > limit:
            raise UnsafeDestination(f'the store sent more than {limit} bytes')
        chunks.append(chunk)
    return b''.join(chunks)
