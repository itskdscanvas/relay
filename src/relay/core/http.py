"""Small helpers for reading requests safely."""

from collections.abc import Sequence
from ipaddress import IPv6Address, ip_address, ip_network
from urllib.parse import urlsplit

from fastapi import Request

from relay.core.config import IPNetwork
from relay.core.errors import Forbidden

UNKNOWN_CLIENT = "unknown"


def client_address(request: Request, trusted_proxies: Sequence[IPNetwork]) -> str:
    """The caller's address, for rate limiting.

    X-Forwarded-For is read from the right, and only for as long as each hop is a proxy we
    trust. Anything further left was supplied by the caller. IPv6 callers are grouped by /64,
    the block a single customer usually controls.
    """
    if request.client is None:
        return UNKNOWN_CLIENT
    forwarded = ",".join(request.headers.getlist("x-forwarded-for")).split(",")
    hops = [hop.strip() for hop in forwarded if hop.strip()]

    address = request.client.host
    while True:
        try:
            parsed = ip_address(address)
        except ValueError:
            return UNKNOWN_CLIENT
        if isinstance(parsed, IPv6Address) and parsed.ipv4_mapped:
            parsed = parsed.ipv4_mapped
        if not hops or not any(parsed in network for network in trusted_proxies):
            break
        address = hops.pop()

    if isinstance(parsed, IPv6Address):
        return str(ip_network((parsed, 64), strict=False))
    return str(parsed)


def refuse_cross_site(request: Request) -> None:
    """Block other sites from signing a visitor in or up through the JSON API."""
    origin = request.headers.get("origin")
    foreign = origin is not None and urlsplit(origin).netloc != request.headers.get("host")
    if foreign or request.headers.get("sec-fetch-site") == "cross-site":
        raise Forbidden("Cross-site requests are not allowed.")


def local_path(target: str | None, default: str) -> str:
    """Return `target` only if it is a path on this site. Browsers treat // and /\\ as hosts."""
    if (
        not target
        or not target.startswith("/")
        or target.startswith("//")
        or "\\" in target
        or any(ord(char) < 0x21 or ord(char) == 0x7F for char in target)
    ):
        return default
    return target
