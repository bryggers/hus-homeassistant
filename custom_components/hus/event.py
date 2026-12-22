"""Event platform for what happens in Hus."""

from dataclasses import dataclass
import logging
from typing import Any

from homeassistant.components.event import EventEntity, EventEntityDescription
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    ACTIVITY_TYPES,
    ROUTINE_EVENT_TYPES,
    SSE_EVENT_ACTIVITY,
    SSE_EVENT_ROUTINE,
)
from .coordinator import HusConfigEntry
from .entity import HusEntity

PARALLEL_UPDATES = 0

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class HusEventEntityDescription(EventEntityDescription):
    """Describe a Hus event entity."""

    sse_event_type: str
    # Field of the payload that decides on the event type, and its values
    type_field: str
    types: dict[str, str]


EVENT_DESCRIPTIONS: tuple[HusEventEntityDescription, ...] = (
    HusEventEntityDescription(
        key="activity",
        translation_key="activity",
        event_types=list(ACTIVITY_TYPES.values()),
        sse_event_type=SSE_EVENT_ACTIVITY,
        type_field="art",
        types=ACTIVITY_TYPES,
    ),
    HusEventEntityDescription(
        key="routine",
        translation_key="routine",
        event_types=list(ROUTINE_EVENT_TYPES.values()),
        sse_event_type=SSE_EVENT_ROUTINE,
        type_field="stand",
        types=ROUTINE_EVENT_TYPES,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HusConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Hus event entities."""
    async_add_entities(
        HusEventEntity(entry.runtime_data, description) for description in EVENT_DESCRIPTIONS
    )


class HusEventEntity(HusEntity, EventEntity):
    """Event entity triggered by Hus SSE events."""

    entity_description: HusEventEntityDescription

    async def async_added_to_hass(self) -> None:
        """Subscribe to coordinator SSE event notifications."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.async_add_event_listener(
                self.entity_description.sse_event_type,
                self._async_handle_event,
            )
        )

    @callback
    def _async_handle_event(self, payload: dict[str, Any]) -> None:
        """Record an incoming SSE event on the entity.

        A kind this version does not know is skipped. Any other type would be a lie,
        and it still is on the event bus.
        """
        description = self.entity_description
        value = str(payload.get(description.type_field))
        if (event_type := description.types.get(value)) is None:
            _LOGGER.debug("No event type for %s %s", description.type_field, value)
            return
        self._trigger_event(event_type, payload)
        self.async_write_ha_state()
