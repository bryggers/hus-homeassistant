"""Translate API errors into Home Assistant exceptions."""

from collections.abc import Iterator
from contextlib import contextmanager

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .api import (
    HusApiError,
    HusAuthError,
    HusBadRequestError,
    HusConflictError,
    HusConnectionError,
    HusForbiddenError,
    HusNotFoundError,
)
from .const import DOMAIN


def error_translation(err: HusApiError) -> tuple[str, dict[str, str] | None]:
    """Return translation key and placeholders for an API error."""
    if isinstance(err, HusAuthError):
        return "invalid_auth", None
    if isinstance(err, HusConnectionError) and err.status is None:
        return "cannot_connect", None
    # Hus explains in its own words why it refused the request
    return "api_error", {"error": err.message}


def to_ha_error(err: HusApiError) -> HomeAssistantError:
    """Return the translated exception for an API error."""
    key, placeholders = error_translation(err)
    refused = isinstance(
        err, HusBadRequestError | HusForbiddenError | HusNotFoundError | HusConflictError
    )
    return (ServiceValidationError if refused else HomeAssistantError)(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


@contextmanager
def translated_errors() -> Iterator[None]:
    """Report refused actions without opening repairs for intentional choices."""
    try:
        yield
    except HusApiError as err:
        raise to_ha_error(err) from err
