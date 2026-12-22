"""Binary sensor platform for the Hus integration."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HusConfigEntry, HusCoordinator, HusData
from .entity import HusEntity, async_keep_entities
from .helpers import first_names

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class HusBinarySensorEntityDescription(BinarySensorEntityDescription):
    """Describe a Hus binary sensor entity."""

    is_on_fn: Callable[[HusCoordinator], bool | None]
    attrs_fn: Callable[[HusData], dict[str, Any]] | None = None
    exists_fn: Callable[[HusData], bool] = lambda _: True


def _not(value: bool | None) -> bool | None:
    """Return the opposite, unless nobody knows."""
    return None if value is None else not value


def _openings(data: HusData) -> dict[str, Any]:
    """Return what keeps the house from being closed."""
    return {
        "open": first_names(data.house.open_names),
        "tilted": first_names(data.house.tilted_names),
        "not_reporting": first_names(data.house.silent_opening_names),
    }


def _locks(data: HusData) -> dict[str, Any]:
    """Return what keeps the house from being locked."""
    return {
        "unlocked": first_names(data.house.unlocked_names),
        "not_reporting": first_names(data.house.unknown_lock_names),
    }


def _stuck(data: HusData) -> dict[str, Any]:
    """Return which routines did not work completely, and why."""
    routines = data.stuck_routines
    return {
        "routines": first_names(routine.name for routine in routines),
        "stuck": first_names(check.label for routine in routines for check in routine.stuck_checks),
    }


BINARY_SENSOR_DESCRIPTIONS: tuple[HusBinarySensorEntityDescription, ...] = (
    HusBinarySensorEntityDescription(
        key="something_open",
        translation_key="something_open",
        device_class=BinarySensorDeviceClass.OPENING,
        is_on_fn=lambda coordinator: _not(coordinator.data.house.everything_closed),
        attrs_fn=_openings,
    ),
    HusBinarySensorEntityDescription(
        key="locks",
        translation_key="locks",
        device_class=BinarySensorDeviceClass.LOCK,
        is_on_fn=lambda coordinator: _not(coordinator.data.house.everything_locked),
        attrs_fn=_locks,
        exists_fn=lambda data: bool(data.house.schloesser),
    ),
    HusBinarySensorEntityDescription(
        key="something_stuck",
        translation_key="something_stuck",
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=lambda coordinator: bool(coordinator.data.stuck_routines),
        attrs_fn=_stuck,
    ),
    HusBinarySensorEntityDescription(
        key="home_assistant_connected",
        translation_key="home_assistant_connected",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        is_on_fn=lambda coordinator: coordinator.data.house.is_connected,
    ),
    HusBinarySensorEntityDescription(
        key="sse_connected",
        translation_key="sse_connected",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        is_on_fn=lambda coordinator: coordinator.sse_connected,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HusConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Hus binary sensor entities."""
    coordinator = entry.runtime_data
    async_keep_entities(
        hass,
        entry,
        Platform.BINARY_SENSOR,
        async_add_entities,
        lambda: {
            description.key: partial(HusBinarySensorEntity, coordinator, description)
            for description in BINARY_SENSOR_DESCRIPTIONS
            if description.exists_fn(coordinator.data)
        },
    )


class HusBinarySensorEntity(HusEntity, BinarySensorEntity):
    """Binary sensor entity for Hus."""

    entity_description: HusBinarySensorEntityDescription

    # Lists of names are for dashboards and notifications, not for the history
    _unrecorded_attributes = frozenset(
        {"open", "tilted", "unlocked", "not_reporting", "routines", "stuck"}
    )

    @property
    def is_on(self) -> bool | None:
        """Return whether the binary sensor is active, None if Hus does not know."""
        return self.entity_description.is_on_fn(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the names behind the state."""
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data)
