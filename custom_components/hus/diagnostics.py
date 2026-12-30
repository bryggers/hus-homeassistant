"""Diagnostics support for the Hus integration."""

from collections import Counter
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_API_KEY, CONF_URL
from homeassistant.core import HomeAssistant

from .const import CONF_HA_USER_ID
from .coordinator import HusConfigEntry

# The addresses as well: People attach this file to a public issue, and Hus opens doors
TO_REDACT: frozenset[str] = frozenset(
    {CONF_API_KEY, CONF_URL, CONF_HA_USER_ID, "haushalt_name", "link"}
)


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: HusConfigEntry,
) -> dict[str, Any]:
    """Return redacted diagnostics, with numbers instead of names."""
    coordinator = entry.runtime_data
    data = coordinator.data
    diagnostics: dict[str, Any] = {
        "entry": {
            "entry_id": entry.entry_id,
            "source": entry.source,
            "data": dict(entry.data),
            "options": dict(entry.options),
        },
        "instance": {
            "version": data.info.version,
            "instanz_id": data.info.instanz_id,
            "haushalt_name": data.info.haushalt_name,
            "link": data.info.link,
            "ha_pfad": data.info.ha_pfad,
            "bereich": data.info.bereich,
            "funktionen": data.info.funktionen.to_dict(),
        },
        "coordinator": {
            "sse_connected": coordinator.sse_connected,
            "consecutive_failures": coordinator.consecutive_failures,
            "last_update_success": coordinator.last_update_success,
            "update_interval_seconds": (
                coordinator.update_interval.total_seconds()
                if coordinator.update_interval is not None
                else None
            ),
        },
        "house": {
            "stand": data.house.stand,
            "alles_zu": data.house.alles_zu,
            "abgeschlossen": data.house.abgeschlossen,
            "zahlen": data.house.zahlen.to_dict(),
            "locks_by_state": Counter(str(lock.stand) for lock in data.house.schloesser),
            "open_by_kind": Counter(str(item.art) for item in data.house.offen),
            "silent_by_kind": Counter(str(item.art) for item in data.house.stumm),
        },
        "routines": [
            {
                "stand": routine.stand,
                "wartet": routine.wartet,
                "gestartet_am": routine.gestartet_am,
                "checks_by_state": Counter(str(check.stand) for check in routine.punkte),
                "zuletzt": routine.zuletzt.stand if routine.zuletzt is not None else None,
            }
            for routine in data.routines
        ],
    }
    return async_redact_data(diagnostics, TO_REDACT)
