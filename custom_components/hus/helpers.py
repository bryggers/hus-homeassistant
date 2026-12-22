"""Small helpers shared by the Hus modules."""

from collections.abc import Iterable
from urllib.parse import urlparse

from .const import MAX_LISTED_NAMES


def normalize_url(raw_url: str) -> str | None:
    """Return a base URL without trailing slash, or None if it is not http(s)."""
    cleaned = raw_url.strip().rstrip("/")
    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    return cleaned


def first_names(names: Iterable[str]) -> list[str]:
    """Return the first few names, to keep state attributes small."""
    return list(names)[:MAX_LISTED_NAMES]
