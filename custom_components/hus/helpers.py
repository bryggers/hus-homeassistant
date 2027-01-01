"""Small helpers shared by the Hus modules."""

from collections.abc import Iterable
from ipaddress import ip_address
import re
from urllib.parse import urlparse

from .const import MAX_LISTED_NAMES


def normalize_url(raw_url: str) -> str | None:
    """Return a base URL without trailing slash, or None if it is not http(s)."""
    try:
        parsed = urlparse(raw_url.strip())
        port = parsed.port
    except ValueError:
        return None
    # The origin also appears in a Markdown link. Reject credentials and delimiters.
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or port == 0
        or not re.fullmatch(r"(?:[\w.-]+|\[[0-9a-fA-F:.]+\])(?::[0-9]+)?", parsed.netloc)
    ):
        return None
    # Hus and Home Assistant live at the root, but people copy the address of a page
    return f"{parsed.scheme}://{parsed.netloc.lower()}"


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
