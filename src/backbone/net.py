"""Outbound URLs set by account holders must point at the public internet.

On a hosted server, a wake-up webhook or a model endpoint is a request the server makes on someone
else's behalf. Without this check an account could aim it at the server's own network (a metadata
service, a database, an admin port). Checked when the setting is saved and again right before each
request, since a name can be re-pointed in between."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

from backbone.services.errors import Invalid


async def check_public_url(url: str, what: str) -> None:
    parts = urlsplit(url)
    host = parts.hostname
    if parts.scheme != "https" or not host:
        raise Invalid(f"{what} must be an https:// URL on this server.")
    try:
        port = parts.port or 443
    except ValueError as e:
        raise Invalid(f"{what} has a bad port.") from e
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as e:
        raise Invalid(f"{what}: can't find the host {host}.") from e
    for *_, sockaddr in infos:
        ip = ipaddress.ip_address(str(sockaddr[0]).split("%")[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast:
            raise Invalid(f"{what} must be on the public internet; {host} points at {ip}, a private address.")
