"""Translate API errors into Home Assistant exceptions."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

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
from .repairs import create_read_only_issue

if TYPE_CHECKING:
    from .coordinator import HusCoordinator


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
def translated_errors(coordinator: HusCoordinator) -> Iterator[None]:
    """Raise API errors inside the block as translated Home Assistant exceptions.

    A key that may only read is fine until something needs more. Then a repair says
    how to change that, because the error itself may end up in a log nobody reads.
    """
    try:
        yield
    except HusForbiddenError as err:
        if not coordinator.data.info.is_read_only:
            raise to_ha_error(err) from err
        create_read_only_issue(coordinator.hass, coordinator.config_entry)
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="read_only") from err
    except HusApiError as err:
        raise to_ha_error(err) from err
