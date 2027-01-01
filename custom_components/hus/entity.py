"""Device and base entity classes for the Hus integration."""

from collections.abc import Callable

from homeassistant.const import CONF_URL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_SLUG, DOMAIN, MANUFACTURER
from .coordinator import HusConfigEntry, HusCoordinator
from .helpers import is_loopback, normalize_url
from .models import HusInfo, HusRoutine


def instance_name(info: HusInfo) -> str:
    """Return a human-friendly name for a Hus instance."""
    if info.haushalt_name:
        return f"Hus ({info.haushalt_name})"
    return "Hus"


def configuration_url(entry: HusConfigEntry, info: HusInfo) -> str:
    """Return the address that opens Hus in a browser."""
    # Without its public address, Hus names localhost
    if (link := normalize_url(info.link or "")) and not is_loopback(link):
        return link
    if info.ha_pfad and (path := info.ha_pfad.strip("/")):
        return f"homeassistant://{path}"
    if slug := entry.data.get(CONF_SLUG):
        return f"homeassistant://app/{slug}"
    return str(entry.data[CONF_URL])


def device_info(entry: HusConfigEntry, info: HusInfo) -> DeviceInfo:
    """Return the service device that represents a Hus instance."""
    return DeviceInfo(
        identifiers={(DOMAIN, str(entry.unique_id))},
        name=instance_name(info),
        manufacturer=MANUFACTURER,
        model="Hus",
        sw_version=info.version,
        configuration_url=configuration_url(entry, info),
        entry_type=DeviceEntryType.SERVICE,
    )


def machine_key(machine_id: str) -> str:
    """Return the key shared by the finish sensor and Assist."""
    return f"finish_time_{machine_id}"


def routine_key(description: EntityDescription, routine: HusRoutine) -> str:
    """Return the key of an entity there is one of for every routine."""
    return f"{description.key}_{routine.id}"


class HusEntity(CoordinatorEntity[HusCoordinator]):
    """Base entity representing a feature of a Hus instance."""

    _attr_has_entity_name = True

    @property
    def available(self) -> bool:
        """House entities need permission to read the house."""
        return super().available and self.coordinator.data.info.allows("lesen")

    def __init__(self, coordinator: HusCoordinator, description: EntityDescription) -> None:
        """Initialize the Hus entity."""
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.unique_id}_{description.key}"
        self._attr_device_info = device_info(entry, coordinator.data.info)


class HusRoutineEntity(HusEntity):
    """Base entity representing one routine, and named after it."""

    def __init__(
        self, coordinator: HusCoordinator, description: EntityDescription, routine: HusRoutine
    ) -> None:
        """Initialize the entity of a routine."""
        super().__init__(coordinator, description)
        self._routine_id = routine.id
        self._attr_unique_id = (
            f"{coordinator.config_entry.unique_id}_{routine_key(description, routine)}"
        )
        self._attr_translation_placeholders = {"routine": routine.name}

    @property
    def routine(self) -> HusRoutine | None:
        """Return the routine, or None if Hus does not list it right now."""
        return self.coordinator.data.get_routine(self._routine_id)

    @property
    def available(self) -> bool:
        """Return whether Hus answers and knows the routine."""
        return super().available and self.routine is not None

    @callback
    def _handle_coordinator_update(self) -> None:
        """Take over a new name if somebody has renamed the routine in Hus."""
        if (routine := self.routine) is not None:
            placeholders = {"routine": routine.name}
            if placeholders != self._attr_translation_placeholders:
                self._attr_translation_placeholders = placeholders
                # Home Assistant caches the translated name separately
                self.__dict__.pop("name", None)
        super()._handle_coordinator_update()


@callback
def async_keep_entities(
    hass: HomeAssistant,
    entry: HusConfigEntry,
    platform: Platform,
    async_add_entities: AddConfigEntryEntitiesCallback,
    get_wanted: Callable[[], dict[str, Callable[[], HusEntity] | None]],
) -> None:
    """Add and remove the entities of a platform, now and whenever Hus has changed.

    The wanted entities are listed by the key their unique ID ends with, with None for
    those that may stay but are not added, because nobody knows yet. Hus does not
    know whether there are locks while it is not connected to Home Assistant, for example
    because both have just started. Nothing is removed then, or people would lose the
    names and areas they have given to the entities.
    """
    coordinator = entry.runtime_data
    added: set[str] = set()

    @callback
    def _async_update() -> None:
        wanted = get_wanted()
        if coordinator.data.house.is_connected:
            registry = er.async_get(hass)
            unique_ids = {f"{entry.unique_id}_{key}" for key in wanted}
            for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
                if entity.domain == platform and entity.unique_id not in unique_ids:
                    # The entity itself goes along with it
                    registry.async_remove(entity.entity_id)
            added.intersection_update(wanted)
        if new := {key: create for key, create in wanted.items() if create and key not in added}:
            async_add_entities([create() for create in new.values()])
            added.update(new)

    entry.async_on_unload(coordinator.async_add_listener(_async_update))
    _async_update()
