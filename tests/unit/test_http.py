from ipaddress import ip_network

import pytest
from fastapi import Request

from relay.core.errors import Forbidden
from relay.core.http import client_address, local_path, refuse_cross_site

PROXIES = [ip_network("10.0.0.0/8")]


def request(peer: str = "203.0.113.9", **headers: str) -> Request:
    raw = [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "client": (peer, 1234), "headers": raw})


def test_forwarded_header_is_ignored_from_strangers() -> None:
    assert client_address(request(x_forwarded_for="1.2.3.4"), PROXIES) == "203.0.113.9"


def test_forwarded_header_is_read_from_the_right() -> None:
    spoofed = request("10.0.0.1", x_forwarded_for="1.2.3.4, 198.51.100.7, 10.0.0.2")
    assert client_address(spoofed, PROXIES) == "198.51.100.7"


def test_ipv6_callers_are_grouped_by_network() -> None:
    first, second = request("2001:db8:1:2::1"), request("2001:db8:1:2:ffff::9")
    assert client_address(first, []) == client_address(second, []) == "2001:db8:1:2::/64"


@pytest.mark.parametrize("target", ["/app", "/app?tab=1", "/a/b#c"])
def test_local_paths_are_kept(target: str) -> None:
    assert local_path(target, "/app") == target


@pytest.mark.parametrize(
    "target",
    [
        None,
        "",
        "app",
        "https://evil.example",
        "//evil.example",
        "/\\evil.example",
        "/\t/evil.example",
        "\n//evil.example",
        "javascript:alert(1)",
    ],
)
def test_other_targets_fall_back(target: str | None) -> None:
    assert local_path(target, "/app") == "/app"


@pytest.mark.parametrize(
    "headers",
    [
        {"host": "relay.example", "origin": "https://evil.example"},
        {"host": "relay.example", "origin": "null"},
        {"host": "relay.example", "sec_fetch_site": "cross-site"},
    ],
)
def test_cross_site_requests_are_refused(headers: dict[str, str]) -> None:
    with pytest.raises(Forbidden):
        refuse_cross_site(request(**headers))


def test_same_origin_and_non_browser_requests_pass() -> None:
    refuse_cross_site(request(host="relay.example", origin="https://relay.example"))
    refuse_cross_site(request(host="relay.example"))
