"""Small helpers shared by the Hus modules."""

from collections.abc import Iterable
from ipaddress import ip_address
from urllib.parse import urlparse

from .const import MAX_LISTED_NAMES


def normalize_url(raw_url: str) -> str | None:
    """Return a base URL without trailing slash, or None if it is not http(s)."""
    try:
        parsed = urlparse(raw_url.strip())
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    # Hus and Home Assistant live at the root, but people copy the address of a page
    return f"{parsed.scheme}://{parsed.netloc}"


def is_loopback(url: str) -> bool:
    """Return whether an address only works on the machine it belongs to."""
    host = urlparse(url).hostname or ""
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return host == "localhost" or host.endswith(".localhost")


def first_names(names: Iterable[str]) -> list[str]:
    """Return the first few names, to keep state attributes small."""
    return list(names)[:MAX_LISTED_NAMES]
