"""Repair issues helpers for the Hus integration."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import (
    DOMAIN,
    REPAIR_AUTH_FAILED_PREFIX,
    REPAIR_DISCONNECTED_PREFIX,
    REPAIR_READ_ONLY_PREFIX,
    REPAIR_UNREACHABLE_PREFIX,
)


def auth_issue_id(entry_id: str) -> str:
    """Return the repair issue ID for a rejected API key."""
    return f"{REPAIR_AUTH_FAILED_PREFIX}{entry_id}"


def read_only_issue_id(entry_id: str) -> str:
    """Return the repair issue ID for an API key that may do too little."""
    return f"{REPAIR_READ_ONLY_PREFIX}{entry_id}"


def unreachable_issue_id(entry_id: str) -> str:
    """Return the repair issue ID for a Hus that does not answer."""
    return f"{REPAIR_UNREACHABLE_PREFIX}{entry_id}"


def disconnected_issue_id(entry_id: str) -> str:
    """Return the repair issue ID for a Hus without Home Assistant."""
    return f"{REPAIR_DISCONNECTED_PREFIX}{entry_id}"


def _create_issue(
    hass: HomeAssistant,
    entry: ConfigEntry,
    issue_id: str,
    translation_key: str,
    severity: ir.IssueSeverity,
) -> None:
    """Create or update a repair issue that names the instance."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        is_persistent=False,
        severity=severity,
        translation_key=translation_key,
        translation_placeholders={
            "name": entry.title,
            "url": str(entry.data.get(CONF_URL, "")),
        },
    )


def create_auth_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Create or update a repair issue for a rejected API key."""
    _create_issue(hass, entry, auth_issue_id(entry.entry_id), "auth_failed", ir.IssueSeverity.ERROR)


def create_read_only_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Create or update a repair issue when something needs more than reading."""
    _create_issue(
        hass, entry, read_only_issue_id(entry.entry_id), "read_only", ir.IssueSeverity.WARNING
    )


def create_unreachable_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Create or update a repair issue when Hus is unreachable."""
    _create_issue(
        hass,
        entry,
        unreachable_issue_id(entry.entry_id),
        "instance_unreachable",
        ir.IssueSeverity.WARNING,
    )


def create_disconnected_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Create or update a repair issue when Hus is not connected to Home Assistant."""
    _create_issue(
        hass,
        entry,
        disconnected_issue_id(entry.entry_id),
        "home_assistant_disconnected",
        ir.IssueSeverity.WARNING,
    )


def clear_contact_issues(hass: HomeAssistant, entry_id: str, *, may_write: bool) -> None:
    """Remove the repair issues that are settled once Hus has answered."""
    ir.async_delete_issue(hass, DOMAIN, auth_issue_id(entry_id))
    ir.async_delete_issue(hass, DOMAIN, unreachable_issue_id(entry_id))
    if may_write:
        ir.async_delete_issue(hass, DOMAIN, read_only_issue_id(entry_id))


def clear_disconnected_issue(hass: HomeAssistant, entry_id: str) -> None:
    """Remove the repair issue about the connection to Home Assistant."""
    ir.async_delete_issue(hass, DOMAIN, disconnected_issue_id(entry_id))


def clear_entry_issues(hass: HomeAssistant, entry_id: str) -> None:
    """Remove all repair issues associated with a config entry."""
    clear_contact_issues(hass, entry_id, may_write=True)
    clear_disconnected_issue(hass, entry_id)
