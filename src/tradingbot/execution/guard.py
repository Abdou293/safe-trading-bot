"""Refuses anything that is not an exchange testnet.

This project never trades real money. The check is an allow-list: an address that is not
known to be a testnet is refused.
"""

from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

TESTNET_HOSTS = frozenset({"api-testnet.bybit.com", "api-testnet.bytick.com"})


class LiveExecutionRefused(RuntimeError):
    pass


def require_testnet(client: Any) -> None:
    """Raise unless every address this client would send requests to is a testnet."""
    if not getattr(client, "isSandboxModeEnabled", False):
        raise LiveExecutionRefused("refused: the exchange client is not in testnet mode")
    urls = client.urls["api"]
    addresses = [urls] if isinstance(urls, str) else list(_flatten(urls))
    if not addresses:
        raise LiveExecutionRefused("refused: the exchange client has no addresses to check")
    for address in addresses:
        host = urlsplit(client.implode_hostname(address)).hostname
        if host not in TESTNET_HOSTS:
            raise LiveExecutionRefused(f"refused: {host} is not a known testnet address")


def _flatten(urls: dict) -> Iterator[str]:
    for value in urls.values():
        if isinstance(value, dict):
            yield from _flatten(value)
        else:
            yield value
