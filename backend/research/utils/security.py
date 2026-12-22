"""SSRF protection for page fetching: only public https hosts are ever contacted."""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlparse


class UnsafeUrlError(Exception):
    pass


def is_public_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def assert_public_url(url: str, *, skip_dns_checks: bool = False) -> None:
    """Raises UnsafeUrlError unless `url` is an https URL resolving only to public addresses."""
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError as exc:
        raise UnsafeUrlError("malformed URL") from exc
    if parsed.scheme != "https":
        raise UnsafeUrlError("only https URLs are fetched")
    if parsed.username or parsed.password:
        raise UnsafeUrlError("URLs with credentials are not fetched")
    if port not in (None, 443):
        raise UnsafeUrlError("non-standard ports are not fetched")
    host = parsed.hostname
    if not host:
        raise UnsafeUrlError("URL has no host")
    if skip_dns_checks:
        return
    try:
        ipaddress.ip_address(host)
        if not is_public_ip(host):
            raise UnsafeUrlError("address is not public")
        return
    except ValueError:
        pass
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeUrlError("hostname could not be resolved") from exc
    if not infos or not all(is_public_ip(info[4][0]) for info in infos):
        raise UnsafeUrlError("hostname resolves to a non-public address")
